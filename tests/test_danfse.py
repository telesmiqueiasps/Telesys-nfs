"""Testes automatizados da Fase 4: geração do DANFSe v2.0 individual (NT 008/2026) e rota API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.sync_repo import DocumentoPronto, gravar_lote_atomico
from telesys_nfse.pdf.danfse import extrair_modelo_danfse, gerar_danfse_pdf_bytes

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
XML_NFSE_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "nfse_ficticia.xml"


def test_geracao_danfse_pdf_valido_e_situacoes() -> None:
    xml = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    # Nota ativa
    pdf_ativa = gerar_danfse_pdf_bytes(xml, situacao="ATIVA")
    assert pdf_ativa.startswith(b"%PDF-")
    assert len(pdf_ativa) > 3000

    # Nota cancelada (com evento vinculado)
    pdf_cancelada = gerar_danfse_pdf_bytes(
        xml,
        situacao="CANCELADA",
        eventos=[
            {
                "tipo_evento": "CANCELAMENTO",
                "data_evento": "2026-03-04T10:00:00-03:00",
                "descricao": "Cancelamento por erro de preenchimento",
            }
        ],
    )
    assert pdf_cancelada.startswith(b"%PDF-")
    assert len(pdf_cancelada) > len(pdf_ativa)

    # Nota substituída
    modelo_sub = extrair_modelo_danfse(xml, situacao="SUBSTITUIDA")
    assert modelo_sub["situacao_label"] == "NFS-e Substituída"
    pdf_sub = gerar_danfse_pdf_bytes(xml, situacao="SUBSTITUIDA")
    assert pdf_sub.startswith(b"%PDF-")


def test_api_download_danfse_individual(tmp_path: Path) -> None:
    banco = tmp_path / "danfse_api.db"
    executar_migracoes(banco)
    xml = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[DocumentoPronto(1, None, "NFSE", None, xml, "2026-03-03T12:17:37-03:00")],
        novo_ultimo_nsu=1,
        caminho_banco=banco,
    )

    token = "token-fase4"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_lista = client.get("/api/notas", headers=headers)
    nota_id = r_lista.json()["itens"][0]["id"]

    r_pdf = client.get(f"/api/pdf/danfse/{nota_id}", headers=headers)
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF-")
    assert "DANFSe_1_" in r_pdf.headers["content-disposition"]
