"""Testes automatizados da Fase 2 NF-e: migração 003, SOAP NFeDistribuicaoDFe, NSU e trava 656."""

from __future__ import annotations

import base64
import gzip
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.nfe_repo import obter_cursor_nfe
from telesys_nfse.banco.repositorios.sync_repo import obter_cursor_nsu
from telesys_nfse.nfe.cliente_dist import (
    ClienteDistNFe,
    montar_envelope_dist_dfe,
    parsear_resposta_dist_dfe,
)
from telesys_nfse.nfe.sincronizador_nfe import sincronizar_nfe_cnpj


def _zip_b64(xml_texto: str) -> str:
    return base64.b64encode(gzip.compress(xml_texto.encode("utf-8"))).decode("ascii")


def _soap_retorno(
    *,
    cstat: str,
    xmotivo: str,
    ult_nsu: int = 0,
    max_nsu: int = 0,
    docs: list[tuple[int, str, str]] | None = None,
) -> str:
    lote_xml = ""
    if docs:
        itens = "".join(
            f'<docZip NSU="{nsu:015d}" schema="{schema}">{_zip_b64(xml)}</docZip>'
            for nsu, schema, xml in docs
        )
        lote_xml = f"<loteDistDFeInt>{itens}</loteDistDFeInt>"

    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap:Body>"
        '<nfeDistDFeInteresseResponse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe">'
        "<nfeDistDFeInteresseResult>"
        '<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">'
        "<tpAmb>2</tpAmb><verAplic>1.4.0</verAplic>"
        f"<cStat>{cstat}</cStat><xMotivo>{xmotivo}</xMotivo>"
        "<dhResp>2026-12-09T11:00:00-03:00</dhResp>"
        f"<ultNSU>{ult_nsu:015d}</ultNSU><maxNSU>{max_nsu:015d}</maxNSU>"
        f"{lote_xml}"
        "</retDistDFeInt>"
        "</nfeDistDFeInteresseResult>"
        "</nfeDistDFeInteresseResponse>"
        "</soap:Body></soap:Envelope>"
    )


def test_envelope_soap_e_parser_doczip() -> None:
    env = montar_envelope_dist_dfe(
        ambiente="homologacao",
        cnpj="12ABC345000199",
        c_uf_autor="25",
        ult_nsu=42,
    ).decode("utf-8")

    assert "<tpAmb>2</tpAmb>" in env
    assert "<cUFAutor>25</cUFAutor>" in env
    assert "<CNPJ>12ABC345000199</CNPJ>" in env
    assert "<ultNSU>000000000000042</ultNSU>" in env

    soap = _soap_retorno(
        cstat="138",
        xmotivo="Documento(s) localizado(s)",
        ult_nsu=2,
        max_nsu=2,
        docs=[
            (1, "resNFe_v1.01.xsd", "<resNFe><chNFe>123</chNFe></resNFe>"),
            (2, "procNFe_v4.00.xsd", "<nfeProc><NFe/></nfeProc>"),
        ],
    )
    resp = parsear_resposta_dist_dfe(soap)
    assert resp.cstat == "138"
    assert resp.ult_nsu == 2
    assert resp.max_nsu == 2
    assert len(resp.documentos) == 2
    assert resp.documentos[0].conteudo_tipo == "RESUMO"
    assert resp.documentos[1].conteudo_tipo == "COMPLETA"


def test_sync_nfe_multilote_trava_persistida_e_isolamento_nsu(tmp_path: Path) -> None:
    banco = tmp_path / "nfe_sync.db"
    executar_migracoes(banco)

    chamadas = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        chamadas["n"] += 1
        corpo = request.content.decode("utf-8")
        if "<ultNSU>000000000000000</ultNSU>" in corpo:
            return httpx.Response(
                200,
                text=_soap_retorno(
                    cstat="138",
                    xmotivo="Documento(s) localizado(s)",
                    ult_nsu=10,
                    max_nsu=20,
                    docs=[(10, "resNFe_v1.01.xsd", "<resNFe><id>10</id></resNFe>")],
                ),
            )
        return httpx.Response(
            200,
            text=_soap_retorno(
                cstat="138",
                xmotivo="Documento(s) localizado(s)",
                ult_nsu=20,
                max_nsu=20,
                docs=[(20, "procNFe_v4.00.xsd", "<nfeProc><id>20</id></nfeProc>")],
            ),
        )

    agora = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)
    client = ClienteDistNFe("homologacao", http_client=httpx.Client(transport=httpx.MockTransport(handler)))

    with client:
        res1 = sincronizar_nfe_cnpj(
            cliente=client,
            ambiente="homologacao",
            cnpj_consulta="07424022000128",
            c_uf_autor="25",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
            agora_utc=agora,
        )

    assert res1["status"] == "CONCLUIDA"
    assert res1["nsu_final"] == 20
    assert res1["documentos_baixados"] == 2
    assert chamadas["n"] == 2

    # Cursor da NFS-e para o mesmo CNPJ permanece independente em 0
    assert obter_cursor_nsu("producao_restrita", "07424022000128", banco)["ultimo_nsu"] == 0
    assert obter_cursor_nfe("homologacao", "07424022000128", banco, agora_utc=agora)["ultimo_nsu"] == 20

    # Tentativa 10 minutos depois -> BLOQUEADO sem chamar a rede (chamadas continua 2!)
    with client:
        res_bloq = sincronizar_nfe_cnpj(
            cliente=client,
            ambiente="homologacao",
            cnpj_consulta="07424022000128",
            c_uf_autor="25",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
            agora_utc=agora + timedelta(minutes=10),
        )

    assert res_bloq["status"] == "BLOQUEADO_AGUARDANDO"
    assert chamadas["n"] == 2


def test_sync_nfe_cstat_656_alinha_ultnsu_e_bloqueia_1h(tmp_path: Path) -> None:
    banco = tmp_path / "nfe_656.db"
    executar_migracoes(banco)

    def handler(request: httpx.Request) -> httpx.Response:
        # Simula NT 2014.002 v1.14 devolvendo ultNSU=350 dentro da rejeição 656
        return httpx.Response(
            200,
            text=_soap_retorno(
                cstat="656",
                xmotivo="Rejeicao: Consumo Indevido. Deve ser utilizado o ultNSU nas solicitacoes subsequentes.",
                ult_nsu=350,
                max_nsu=350,
            ),
        )

    agora = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    client = ClienteDistNFe("homologacao", http_client=httpx.Client(transport=httpx.MockTransport(handler)))

    with client:
        res = sincronizar_nfe_cnpj(
            cliente=client,
            ambiente="homologacao",
            cnpj_consulta="07424022000128",
            c_uf_autor="25",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
            agora_utc=agora,
        )

    assert res["status"] == "CONSUMO_INDEVIDO"
    assert res["nsu_final"] == 350

    cursor = obter_cursor_nfe("homologacao", "07424022000128", banco, agora_utc=agora + timedelta(minutes=5))
    assert cursor["ultimo_nsu"] == 350
    assert cursor["bloqueado_consumo_indevido"] is True

    # Após 66 minutos, trava expira automaticamente
    cursor_depois = obter_cursor_nfe("homologacao", "07424022000128", banco, agora_utc=agora + timedelta(minutes=66))
    assert cursor_depois["bloqueado_consumo_indevido"] is False
