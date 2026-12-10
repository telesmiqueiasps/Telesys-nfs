"""Testes automatizados da Fase 6: exportação para Excel (.xlsx) e pacote ZIP de XMLs originais."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.sync_repo import DocumentoPronto, gravar_lote_atomico

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
XML_NFSE_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "nfse_ficticia.xml"
XML_EVENTO_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "evento_cancelamento_ficticio.xml"


def test_exportacao_excel_e_zip_xmls(tmp_path: Path) -> None:
    banco = tmp_path / "export.db"
    executar_migracoes(banco)

    xml_nfse = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")
    xml_evento = XML_EVENTO_EXEMPLO.read_text(encoding="utf-8")

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[
            DocumentoPronto(1, None, "NFSE", None, xml_nfse, "2026-03-03T12:17:37-03:00"),
            DocumentoPronto(2, None, "EVENTO", "CANCELAMENTO", xml_evento, "2026-03-04T10:00:00-03:00"),
        ],
        novo_ultimo_nsu=2,
        caminho_banco=banco,
    )

    token = "token-fase6"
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

    # Exportação Excel (.xlsx)
    r_xlsx = client.post(
        "/api/exportacao/excel",
        headers=headers,
        json={"nota_ids": [nota_id], "periodo": "2026-03"},
    )
    assert r_xlsx.status_code == 200
    assert "_2026-03.xlsx" in r_xlsx.headers["content-disposition"]

    wb = load_workbook(BytesIO(r_xlsx.content))
    ws = wb.active
    assert ws.cell(1, 1).value == "Número"
    assert ws.cell(2, 1).value == "1"
    assert ws.cell(2, 6).value == "CANCELADA"
    assert ws.cell(3, 1).value == "Totais"
    assert str(ws.cell(3, 13).value).startswith("=SUM(")

    # Exportação ZIP de XMLs originais + eventos vinculados
    r_zip = client.post(
        "/api/exportacao/xml-zip",
        headers=headers,
        json={"nota_ids": [nota_id], "periodo": "2026-03"},
    )
    assert r_zip.status_code == 200
    assert "_2026-03.zip" in r_zip.headers["content-disposition"]

    with zipfile.ZipFile(BytesIO(r_zip.content), "r") as zf:
        nomes = zf.namelist()
        assert any(n.startswith("NFSe_1_") and n.endswith(".xml") for n in nomes)
        assert any(n.startswith("eventos/Evento_") and n.endswith(".xml") for n in nomes)
        xml_no_zip = zf.read(next(n for n in nomes if n.startswith("NFSe_1_"))).decode("utf-8")
        assert xml_no_zip == xml_nfse
