"""Testes automatizados da Fase 2: cliente ADN, controle de NSU, atomicidade, eventos e HTTP 429."""

from __future__ import annotations

import base64
import gzip
import json
import threading
from pathlib import Path

import httpx
import pytest

from telesys_nfse.adn.cliente import ClienteADN, descompactar_xml_adn
from telesys_nfse.adn.sincronizador import sincronizar_cnpj_nsu
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.sync_repo import (
    listar_historico_sincronizacao,
    obter_cursor_nsu,
)


def _compactar_xml(xml_texto: str) -> str:
    return base64.b64encode(gzip.compress(xml_texto.encode("utf-8"))).decode("ascii")


def _criar_cliente_mock(ambiente: str, handler) -> ClienteADN:
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)
    return ClienteADN(ambiente=ambiente, http_client=http_client)


def test_descompactacao_preserva_xml_original() -> None:
    xml_original = '<?xml version="1.0" encoding="UTF-8"?><NFSe versao="1.00"><infNFSe>Teste &amp; Acentuação</infNFSe></NFSe>'
    codificado = _compactar_xml(xml_original)
    assert descompactar_xml_adn(codificado) == xml_original


def test_sincronizacao_multilote_fim_404_e_cursor_separado(tmp_path: Path) -> None:
    banco = tmp_path / "sync.db"
    executar_migracoes(banco)

    chamadas_nsu: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nsu_str = request.url.path.split("/")[-1]
        chamadas_nsu.append(nsu_str)

        if nsu_str == "0":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "TipoAmbiente": "HOMOLOGACAO",
                    "LoteDFe": [
                        {
                            "NSU": 1,
                            "ChaveAcesso": "NFSE_CHAVE_0001",
                            "TipoDocumento": "NFSE",
                            "TipoEvento": None,
                            "ArquivoXml": _compactar_xml("<NFSe><id>1</id></NFSe>"),
                            "DataHoraGeracao": "2026-12-01T10:00:00Z",
                        },
                        {
                            "NSU": 2,
                            "ChaveAcesso": "NFSE_CHAVE_0002",
                            "TipoDocumento": "NFSE",
                            "TipoEvento": None,
                            "ArquivoXml": _compactar_xml("<NFSe><id>2</id></NFSe>"),
                            "DataHoraGeracao": "2026-12-01T10:05:00Z",
                        },
                    ],
                },
            )
        if nsu_str == "2":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "TipoAmbiente": "HOMOLOGACAO",
                    "LoteDFe": [
                        {
                            "NSU": 3,
                            "ChaveAcesso": "NFSE_CHAVE_0003",
                            "TipoDocumento": "NFSE",
                            "TipoEvento": None,
                            "ArquivoXml": _compactar_xml("<NFSe><id>3</id></NFSe>"),
                            "DataHoraGeracao": "2026-12-01T10:10:00Z",
                        }
                    ],
                },
            )
        return httpx.Response(
            404,
            json={
                "StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO",
                "TipoAmbiente": "HOMOLOGACAO",
                "LoteDFe": None,
            },
        )

    with _criar_cliente_mock("producao_restrita", handler) as cliente:
        res = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res["status"] == "CONCLUIDA"
    assert res["nsu_inicial"] == 0
    assert res["nsu_final"] == 3
    assert res["documentos_baixados"] == 3
    assert res["notas_inseridas"] == 3
    assert chamadas_nsu == ["0", "2", "3"]

    # Cursor de produção restrita avançou para 3; cursor de produção continua em 0
    assert obter_cursor_nsu("producao_restrita", "12345678000199", banco)["ultimo_nsu"] == 3
    assert obter_cursor_nsu("producao", "12345678000199", banco)["ultimo_nsu"] == 0

    historico = listar_historico_sincronizacao(10, banco)
    assert len(historico) == 1
    assert historico[0]["status"] == "CONCLUIDA"


def test_evento_antes_da_nota_e_substituicao_depois_da_nota(tmp_path: Path) -> None:
    banco = tmp_path / "eventos.db"
    executar_migracoes(banco)

    def handler(request: httpx.Request) -> httpx.Response:
        nsu_str = request.url.path.split("/")[-1]
        if nsu_str == "0":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        # Evento de cancelamento chega ANTES da nota CHAVE_A
                        {
                            "NSU": 10,
                            "ChaveAcesso": "CHAVE_A",
                            "TipoDocumento": "EVENTO",
                            "TipoEvento": "CANCELAMENTO",
                            "ArquivoXml": _compactar_xml("<evento><tipo>CANCELAMENTO</tipo></evento>"),
                            "DataHoraGeracao": "2026-12-02T09:00:00Z",
                        },
                        # Nota CHAVE_B chega normal
                        {
                            "NSU": 11,
                            "ChaveAcesso": "CHAVE_B",
                            "TipoDocumento": "NFSE",
                            "TipoEvento": None,
                            "ArquivoXml": _compactar_xml("<NFSe><chave>CHAVE_B</chave></NFSe>"),
                            "DataHoraGeracao": "2026-12-02T09:05:00Z",
                        },
                    ],
                },
            )
        if nsu_str == "11":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        # Nota CHAVE_A chega DEPOIS do seu evento de cancelamento
                        {
                            "NSU": 12,
                            "ChaveAcesso": "CHAVE_A",
                            "TipoDocumento": "NFSE",
                            "TipoEvento": None,
                            "ArquivoXml": _compactar_xml("<NFSe><chave>CHAVE_A</chave></NFSe>"),
                            "DataHoraGeracao": "2026-12-02T08:50:00Z",
                        },
                        # Evento de substituição chega DEPOIS da nota CHAVE_B
                        {
                            "NSU": 13,
                            "ChaveAcesso": "CHAVE_B",
                            "TipoDocumento": "EVENTO",
                            "TipoEvento": "CANCELAMENTO_POR_SUBSTITUICAO",
                            "ArquivoXml": _compactar_xml("<evento><tipo>SUBST</tipo></evento>"),
                            "DataHoraGeracao": "2026-12-02T09:30:00Z",
                        },
                    ],
                },
            )
        return httpx.Response(404, json={"StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO"})

    with _criar_cliente_mock("producao_restrita", handler) as cliente:
        res = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res["status"] == "CONCLUIDA"

    with obter_conexao(banco) as conn:
        notas = {
            r["chave_acesso"]: r["situacao"]
            for r in conn.execute("SELECT chave_acesso, situacao FROM notas_fiscais").fetchall()
        }
        pendentes = conn.execute("SELECT COUNT(*) AS c FROM eventos_nota WHERE aplicado = 0").fetchone()["c"]

    assert notas["CHAVE_A"] == "CANCELADA"
    assert notas["CHAVE_B"] == "SUBSTITUIDA"
    assert pendentes == 0


def test_falha_no_lote_nao_avanca_nsu(tmp_path: Path) -> None:
    banco = tmp_path / "atomico.db"
    executar_migracoes(banco)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                "LoteDFe": [
                    {
                        "NSU": 1,
                        "ChaveAcesso": "CHAVE_OK",
                        "TipoDocumento": "NFSE",
                        "ArquivoXml": _compactar_xml("<NFSe>ok</NFSe>"),
                    },
                    {
                        "NSU": 2,
                        "ChaveAcesso": "CHAVE_CORROMPIDA",
                        "TipoDocumento": "NFSE",
                        "ArquivoXml": "NAO_E_GZIP_VALIDO!!!",
                    },
                ],
            },
        )

    with _criar_cliente_mock("producao_restrita", handler) as cliente:
        res = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res["status"] == "ERRO"
    assert obter_cursor_nsu("producao_restrita", "12345678000199", banco)["ultimo_nsu"] == 0

    with obter_conexao(banco) as conn:
        total_dfe = conn.execute("SELECT COUNT(*) AS c FROM documentos_dfe").fetchone()["c"]
    assert total_dfe == 0


def test_respeita_http_429_e_rejeicao_400(tmp_path: Path) -> None:
    banco = tmp_path / "rate.db"
    executar_migracoes(banco)

    tentativa = {"n": 0}

    def handler_429(request: httpx.Request) -> httpx.Response:
        tentativa["n"] += 1
        if tentativa["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        if tentativa["n"] == 2:
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        {
                            "NSU": 5,
                            "ChaveAcesso": "CHAVE_429",
                            "TipoDocumento": "NFSE",
                            "ArquivoXml": _compactar_xml("<NFSe>429</NFSe>"),
                        }
                    ],
                },
            )
        return httpx.Response(404, json={"StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO"})

    with _criar_cliente_mock("producao_restrita", handler_429) as cliente:
        res = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res["status"] == "CONCLUIDA"
    assert res["nsu_final"] == 5
    assert tentativa["n"] == 3

    # Rejeição HTTP 400 com corpo estruturado
    def handler_400(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "StatusProcessamento": "REJEICAO",
                "Erros": [
                    {"Codigo": "E2245", "Descricao": "Contribuinte sem procuração ou não autorizado"}
                ],
            },
        )

    with _criar_cliente_mock("producao_restrita", handler_400) as cliente:
        res_400 = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res_400["status"] == "REJEICAO"
    assert "E2245" in res_400["mensagem"]


def test_interrupcao_retomada_e_protecao_contra_nsu_inclusivo(tmp_path: Path) -> None:
    banco = tmp_path / "pausa.db"
    executar_migracoes(banco)

    parar = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        nsu_str = request.url.path.split("/")[-1]
        if nsu_str == "0":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        {
                            "NSU": 1,
                            "ChaveAcesso": "CHAVE_1",
                            "TipoDocumento": "NFSE",
                            "ArquivoXml": _compactar_xml("<NFSe>1</NFSe>"),
                        }
                    ],
                },
            )
        if nsu_str == "1":
            return httpx.Response(
                200,
                json={
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        # Simula API inclusiva devolvendo o mesmo NSU 1 (não deve entrar em loop infinito)
                        {
                            "NSU": 1,
                            "ChaveAcesso": "CHAVE_1",
                            "TipoDocumento": "NFSE",
                            "ArquivoXml": _compactar_xml("<NFSe>1</NFSe>"),
                        }
                    ],
                },
            )
        return httpx.Response(404, json={"StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO"})

    # Interrompe após o 1º lote salvo
    def ao_progresso(dados: dict) -> None:
        if dados["lotes_consultados"] == 1:
            parar.set()

    with _criar_cliente_mock("producao_restrita", handler) as cliente:
        res1 = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            parar_event=parar,
            pausa_entre_lotes_s=0.0,
            on_progresso=ao_progresso,
        )

    assert res1["status"] == "INTERROMPIDA"
    assert res1["nsu_final"] == 1

    # Retoma a partir do NSU 1 e testa proteção anti-loop / deduplicação
    with _criar_cliente_mock("producao_restrita", handler) as cliente:
        res2 = sincronizar_cnpj_nsu(
            cliente=cliente,
            ambiente="producao_restrita",
            cnpj_consulta="12345678000199",
            caminho_banco=banco,
            pausa_entre_lotes_s=0.0,
        )

    assert res2["status"] == "CONCLUIDA"
    assert res2["nsu_inicial"] == 1
    assert res2["documentos_baixados"] == 0
