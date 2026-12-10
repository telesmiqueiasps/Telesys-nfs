"""Testes automatizados da Fase 2 CT-e: SOAP mTLS CTeDistribuicaoDFe, NSU, consumo indevido e alerta 60 dias."""

from __future__ import annotations

import base64
import gzip
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.cte_repo import obter_cursor_cte
from telesys_nfse.banco.repositorios.nfe_repo import obter_cursor_nfe
from telesys_nfse.cte.cliente_dist import (
    ClienteCTeDist,
    montar_envelope_soap_cte,
    montar_xml_dist_dfe_cte,
    parsear_resposta_soap_cte,
)
from telesys_nfse.cte.sincronizador_cte import sincronizar_empresa_cte


def _zip_b64(xml: str) -> str:
    return base64.b64encode(gzip.compress(xml.encode("utf-8"))).decode("ascii")


def _envelope_ret_cte(
    *,
    cstat: str,
    xmotivo: str,
    ult_nsu: int,
    max_nsu: int,
    docs: list[tuple[int, str, str]] | None = None,
) -> bytes:
    lote = ""
    if docs:
        partes = [
            f'<docZip NSU="{nsu:015d}" schema="{schema}">{_zip_b64(xml)}</docZip>'
            for nsu, schema, xml in docs
        ]
        lote = f"<loteDistDFeInt>{''.join(partes)}</loteDistDFeInt>"

    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
        "<soap:Body>"
        '<cteDistDFeInteresseResponse xmlns="http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe">'
        "<cteDistDFeInteresseResult>"
        '<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/cte" versao="1.00">'
        "<tpAmb>2</tpAmb>"
        "<verAplic>1.00</verAplic>"
        f"<cStat>{cstat}</cStat>"
        f"<xMotivo>{xmotivo}</xMotivo>"
        "<dhResp>2026-12-09T18:00:00-03:00</dhResp>"
        f"<ultNSU>{ult_nsu:015d}</ultNSU>"
        f"<maxNSU>{max_nsu:015d}</maxNSU>"
        f"{lote}"
        "</retDistDFeInt>"
        "</cteDistDFeInteresseResult>"
        "</cteDistDFeInteresseResponse>"
        "</soap:Body>"
        "</soap:Envelope>"
    ).encode("utf-8")


def test_envelope_soap_cte_e_descompactacao_doczip() -> None:
    xml_dist = montar_xml_dist_dfe_cte(
        ambiente="homologacao",
        uf_autor="25",
        cnpj_ou_cpf="11.222.333/0001-81",
        ult_nsu=42,
    )
    assert 'versao="1.00"' in xml_dist
    assert 'xmlns="http://www.portalfiscal.inf.br/cte"' in xml_dist
    assert "<ultNSU>000000000000042</ultNSU>" in xml_dist
    # Não deve usar prefixo no namespace do distDFeInt (cStat 404)
    assert "<ns0:" not in xml_dist

    xml_cons = montar_xml_dist_dfe_cte(
        ambiente="homologacao",
        uf_autor="25",
        cnpj_ou_cpf="11222333000181",
        cons_nsu=99,
    )
    assert "<consNSU><NSU>000000000000099</NSU></consNSU>" in xml_cons

    env = montar_envelope_soap_cte(xml_dist)
    assert "cteDistDFeInteresse" in env
    assert "cteDadosMsg" in env

    xml_cte_exemplo = '<cteProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte"><CTe/></cteProc>'
    resp = parsear_resposta_soap_cte(
        _envelope_ret_cte(
            cstat="138",
            xmotivo="Documento localizado",
            ult_nsu=43,
            max_nsu=50,
            docs=[(43, "procCTe_v4.00.xsd", xml_cte_exemplo)],
        )
    )
    assert resp.cstat == "138"
    assert resp.ult_nsu == 43
    assert resp.max_nsu == 50
    assert len(resp.documentos) == 1
    assert resp.documentos[0].conteudo_tipo == "CTE"
    assert resp.documentos[0].xml_original == xml_cte_exemplo


def test_sync_cte_multilote_trava_1h_isolamento_nsu_e_alerta_60_dias(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_cte_dist.db"
    executar_migracoes(banco)

    chamadas = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            return httpx.Response(
                200,
                content=_envelope_ret_cte(
                    cstat="138",
                    xmotivo="Documento localizado",
                    ult_nsu=10,
                    max_nsu=12,
                    docs=[(10, "procCTe_v4.00.xsd", '<cteProc versao="4.00"><CTe/></cteProc>')],
                ),
            )
        return httpx.Response(
            200,
            content=_envelope_ret_cte(
                cstat="138",
                xmotivo="Documento localizado",
                ult_nsu=12,
                max_nsu=12,
                docs=[(12, "procEventoCTe_v4.00.xsd", '<procEventoCTe versao="4.00"/>')],
            ),
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    cliente = ClienteCTeDist("homologacao", http_client=http_client)
    agora_base = datetime(2026, 10, 1, 12, 0, 0, tzinfo=timezone.utc)

    res = sincronizar_empresa_cte(
        cliente=cliente,
        ambiente="homologacao",
        uf_autor="25",
        cnpj_consulta="11222333000181",
        caminho_banco=banco,
        pausa_entre_lotes=0,
        agora_fn=lambda: agora_base,
    )
    assert res["status"] == "CONCLUIDO"
    assert res["nsu_final"] == 12
    assert res["documentos_baixados"] == 2
    assert chamadas["n"] == 2

    # Cursor da NF-e continua isolado em 0
    assert obter_cursor_nfe("homologacao", "11222333000181", banco)["ultimo_nsu"] == 0

    # Tentativa imediata (10 min depois) deve ser bloqueada localmente sem chamar o WS
    res_bloq = sincronizar_empresa_cte(
        cliente=cliente,
        ambiente="homologacao",
        uf_autor="25",
        cnpj_consulta="11222333000181",
        caminho_banco=banco,
        pausa_entre_lotes=0,
        agora_fn=lambda: agora_base + timedelta(minutes=10),
    )
    assert res_bloq["status"] == "BLOQUEADO_CONSUMO"
    assert chamadas["n"] == 2  # nenhuma chamada nova!

    # Após 61 dias sem sincronizar, cursor deve sinalizar alerta_retencao_60_dias=True
    cur_61 = obter_cursor_cte(
        "homologacao",
        "11222333000181",
        banco,
        agora_utc=agora_base + timedelta(days=61),
    )
    assert cur_61["alerta_retencao_60_dias"] is True
    assert cur_61["dias_sem_sincronizar"] >= 60


def test_sync_cte_cstat_656_alinha_nsu_e_bloqueia(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_cte_656.db"
    executar_migracoes(banco)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=_envelope_ret_cte(
                cstat="656",
                xmotivo="Rejeicao: Consumo Indevido",
                ult_nsu=500,
                max_nsu=500,
            ),
        )

    cliente = ClienteCTeDist("homologacao", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    agora_base = datetime(2026, 12, 9, 15, 0, 0, tzinfo=timezone.utc)

    res = sincronizar_empresa_cte(
        cliente=cliente,
        ambiente="homologacao",
        uf_autor="25",
        cnpj_consulta="11222333000181",
        caminho_banco=banco,
        pausa_entre_lotes=0,
        agora_fn=lambda: agora_base,
    )
    assert res["status"] == "BLOQUEADO_CONSUMO"
    assert res["ultimo_cstat"] == "656"
    cur = obter_cursor_cte("homologacao", "11222333000181", banco, agora_utc=agora_base + timedelta(minutes=5))
    assert cur["ultimo_nsu"] == 500
    assert cur["bloqueado_consumo_indevido"] is True
