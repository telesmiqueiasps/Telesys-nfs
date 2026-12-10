"""Testes automatizados da Fase 5: PDF único em lote, bookmarks, capa, exclusão de canceladas/substituídas e falhas."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.sync_repo import DocumentoPronto, gravar_lote_atomico
from telesys_nfse.pdf.lote import OpcoesLotePDF, gerar_pdf_lote_arquivo, sugerir_nome_arquivo_lote

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
XML_NFSE_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "nfse_ficticia.xml"


def _clonar_xml_com_numero(xml_base: str, numero: str, chave_sufixo: str, prestador: str) -> str:
    chave_nova = f"2111300221122233300018100000000000012603000000{chave_sufixo}"
    return (
        xml_base.replace("NFS21113002211222333000181000000000000126030000000010", f"NFS{chave_nova}")
        .replace("<nNFSe>1</nNFSe>", f"<nNFSe>{numero}</nNFSe>")
        .replace("PRESTADOR FICTICIO LTDA", prestador)
    )


def test_nome_sugerido_lote() -> None:
    assert (
        sugerir_nome_arquivo_lote("07.424.022/0001-28", "2026-12")
        == "TelesysNFSe_07424022000128_2026-12.pdf"
    )


def test_lote_exclui_canceladas_substituidas_e_gera_bookmarks_e_capa(tmp_path: Path) -> None:
    banco = tmp_path / "lote.db"
    executar_migracoes(banco)
    xml_base = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    xml_1 = _clonar_xml_com_numero(xml_base, "10", "0010", "BETA SERVICOS LTDA")
    xml_2 = _clonar_xml_com_numero(xml_base, "20", "0020", "ALFA SERVICOS LTDA")
    xml_3 = _clonar_xml_com_numero(xml_base, "30", "0030", "GAMA CANCELADA LTDA")
    xml_4 = _clonar_xml_com_numero(xml_base, "40", "0040", "DELTA SUBSTITUIDA LTDA")

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[
            DocumentoPronto(1, None, "NFSE", None, xml_1, "2026-03-03T12:00:00-03:00"),
            DocumentoPronto(2, None, "NFSE", None, xml_2, "2026-03-04T12:00:00-03:00"),
            DocumentoPronto(3, None, "NFSE", None, xml_3, "2026-03-05T12:00:00-03:00"),
            DocumentoPronto(4, None, "NFSE", None, xml_4, "2026-03-06T12:00:00-03:00"),
        ],
        novo_ultimo_nsu=4,
        caminho_banco=banco,
    )

    with obter_conexao(banco) as conn:
        conn.execute("UPDATE notas_fiscais SET situacao = 'CANCELADA' WHERE numero = '30'")
        conn.execute("UPDATE notas_fiscais SET situacao = 'SUBSTITUIDA' WHERE numero = '40'")
        ids = [r["id"] for r in conn.execute("SELECT id FROM notas_fiscais ORDER BY id").fetchall()]

    # Padrão: exclui cancelada e substituída -> 2 notas geradas + 1 capa = 3 páginas
    pdf_padrao = tmp_path / "lote_padrao.pdf"
    res = gerar_pdf_lote_arquivo(
        OpcoesLotePDF(
            nota_ids=ids,
            ordenar_por="prestador",
            incluir_canceladas=False,
            incluir_substituidas=False,
            incluir_capa=True,
            cnpj_nome_arquivo="99888777000100",
            periodo_nome_arquivo="2026-03",
        ),
        pdf_padrao,
        caminho_banco=banco,
    )
    assert res["geradas"] == 2
    assert res["ignoradas_situacao"] == 2
    assert res["falhas"] == []
    conteudo = pdf_padrao.read_bytes()
    assert conteudo.startswith(b"%PDF-")
    assert b"/Outlines" in conteudo  # bookmarks presentes

    # Com inclusão de canceladas e substituídas -> 4 notas geradas
    pdf_todas = tmp_path / "lote_todas.pdf"
    res_todas = gerar_pdf_lote_arquivo(
        OpcoesLotePDF(
            nota_ids=ids,
            ordenar_por="numero",
            incluir_canceladas=True,
            incluir_substituidas=True,
            incluir_capa=False,
        ),
        pdf_todas,
        caminho_banco=banco,
    )
    assert res_todas["geradas"] == 4
    assert res_todas["ignoradas_situacao"] == 0


def test_lote_reporta_falha_parcial_sem_omitir_em_silencio(tmp_path: Path) -> None:
    banco = tmp_path / "falha.db"
    executar_migracoes(banco)
    xml_ok = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[
            DocumentoPronto(1, None, "NFSE", None, xml_ok, "2026-03-03T12:00:00-03:00"),
            DocumentoPronto(2, "CHAVE_QUEBRADA", "NFSE", None, "<NFSe><quebrado/></NFSe>", "2026-03-04T12:00:00-03:00"),
        ],
        novo_ultimo_nsu=2,
        caminho_banco=banco,
    )

    with obter_conexao(banco) as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM notas_fiscais ORDER BY id").fetchall()]

    pdf_out = tmp_path / "lote_parcial.pdf"
    res = gerar_pdf_lote_arquivo(
        OpcoesLotePDF(nota_ids=ids, incluir_capa=True),
        pdf_out,
        caminho_banco=banco,
    )
    assert res["geradas"] == 1
    assert len(res["falhas"]) == 1
    assert res["falhas"][0]["chave_acesso"] == "CHAVE_QUEBRADA"
    assert pdf_out.exists()


def test_api_pdf_lote_assincrono(tmp_path: Path) -> None:
    banco = tmp_path / "api_lote.db"
    executar_migracoes(banco)
    xml_ok = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[DocumentoPronto(1, None, "NFSE", None, xml_ok, "2026-03-03T12:00:00-03:00")],
        novo_ultimo_nsu=1,
        caminho_banco=banco,
    )

    token = "token-fase5"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_notas = client.get("/api/notas", headers=headers)
    nota_id = r_notas.json()["itens"][0]["id"]

    r_start = client.post(
        "/api/pdf/lote",
        headers=headers,
        json={
            "nota_ids": [nota_id],
            "ordenar_por": "data",
            "incluir_capa": True,
            "periodo": "2026-03",
        },
    )
    assert r_start.status_code == 200
    job_id = r_start.json()["job_id"]

    # Aguarda conclusão do worker em segundo plano
    status_final = None
    for _ in range(40):
        r_st = client.get(f"/api/pdf/lote/{job_id}/status", headers=headers)
        status_final = r_st.json()
        if status_final["status"] in ("CONCLUIDO", "ERRO"):
            break
        time.sleep(0.1)

    assert status_final is not None
    assert status_final["status"] == "CONCLUIDO"
    assert status_final["geradas"] == 1

    r_down = client.get(f"/api/pdf/lote/{job_id}/baixar", headers=headers)
    assert r_down.status_code == 200
    assert r_down.content.startswith(b"%PDF-")
    assert "TelesysNFSe_" in r_down.headers["content-disposition"]
    assert "_2026-03.pdf" in r_down.headers["content-disposition"]
