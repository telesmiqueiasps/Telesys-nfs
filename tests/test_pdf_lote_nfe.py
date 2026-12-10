"""Testes automatizados da Fase 6 NF-e: PDF único em lote de DANFEs, Excel, ZIP e Painel."""

from __future__ import annotations

import time
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.nfe_repo import DocumentoNFePronto, gravar_lote_nfe_atomico
from telesys_nfse.pdf.lote_nfe import (
    OpcoesLoteNFe,
    gerar_pdf_lote_nfe_arquivo,
    sugerir_nome_arquivo_lote_nfe,
)


def _xml_nfe_lote(numero: int, chave_sufixo: str, valor: float) -> str:
    chave = f"252612112223330001815500100000{chave_sufixo:0>14}"[:44]
    return f"""<?xml version="1.0" encoding="utf-8"?>
<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe xmlns="http://www.portalfiscal.inf.br/nfe">
    <infNFe versao="4.00" Id="NFe{chave}">
      <ide>
        <cUF>25</cUF><natOp>VENDA</natOp><mod>55</mod><serie>1</serie><nNF>{numero}</nNF>
        <dhEmi>2026-12-09T10:00:00-03:00</dhEmi><tpNF>1</tpNF><tpAmb>1</tpAmb>
      </ide>
      <emit>
        <CNPJ>11222333000181</CNPJ><xNome>FORNECEDOR LOTE {numero} LTDA</xNome>
        <enderEmit><xLgr>RUA A</xLgr><nro>1</nro><xBairro>CENTRO</xBairro><xMun>SOUSA</xMun><UF>PB</UF><CEP>58800000</CEP></enderEmit>
        <IE>160000001</IE><CRT>3</CRT>
      </emit>
      <dest>
        <CNPJ>99888777000166</CNPJ><xNome>CLIENTE LOTE SA</xNome>
        <enderDest><xLgr>AV B</xLgr><nro>2</nro><xBairro>CENTRO</xBairro><xMun>SOUSA</xMun><UF>PB</UF><CEP>58800000</CEP></enderDest>
      </dest>
      <det nItem="1">
        <prod>
          <cProd>C{numero}</cProd><xProd>ITEM LOTE {numero}</xProd><NCM>12072900</NCM>
          <CFOP>5102</CFOP><uCom>UN</uCom><qCom>1.0000</qCom><vUnCom>{valor:.2f}</vUnCom><vProd>{valor:.2f}</vProd>
        </prod>
        <imposto>
          <ICMS><ICMS00><orig>0</orig><CST>00</CST><vBC>{valor:.2f}</vBC><pICMS>18.00</pICMS><vICMS>{valor*0.18:.2f}</vICMS></ICMS00></ICMS>
        </imposto>
      </det>
      <total>
        <ICMSTot>
          <vBC>{valor:.2f}</vBC><vICMS>{valor*0.18:.2f}</vICMS><vBCST>0.00</vBCST><vST>0.00</vST>
          <vProd>{valor:.2f}</vProd><vFrete>0.00</vFrete><vSeg>0.00</vSeg><vDesc>0.00</vDesc>
          <vII>0.00</vII><vIPI>0.00</vIPI><vPIS>0.00</vPIS><vCOFINS>0.00</vCOFINS>
          <vOutro>0.00</vOutro><vNF>{valor:.2f}</vNF>
        </ICMSTot>
      </total>
      <transp><modFrete>9</modFrete></transp>
    </infNFe>
  </NFe>
  <protNFe versao="4.00">
    <infProt><tpAmb>1</tpAmb><chNFe>{chave}</chNFe><dhRecbto>2026-12-09T10:01:00-03:00</dhRecbto><nProt>125260000000{numero}</nProt><cStat>100</cStat></infProt>
  </protNFe>
</nfeProc>"""


XML_RESUMO_LOTE = """<?xml version="1.0" encoding="utf-8"?>
<resNFe versao="1.01" xmlns="http://www.portalfiscal.inf.br/nfe">
  <chNFe>25261211222333000181550010000009991000009991</chNFe>
  <CNPJ>11222333000181</CNPJ>
  <xNome>FORNECEDOR SO RESUMO LTDA</xNome>
  <dhEmi>2026-12-09T10:00:00-03:00</dhEmi>
  <tpNF>1</tpNF>
  <vNF>500.00</vNF>
  <cSitNFe>1</cSitNFe>
</resNFe>"""


def test_nome_sugerido_lote_nfe() -> None:
    assert sugerir_nome_arquivo_lote_nfe("07.424.022/0001-28", "2026-12") == "TelesysNFe_07424022000128_2026-12.pdf"


def test_lote_danfe_capa_resumos_exportacoes_e_painel(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_lote_nfe.db"
    executar_migracoes(banco)

    gravar_lote_nfe_atomico(
        ambiente="producao",
        cnpj_consulta="99888777000166",
        documentos=[
            DocumentoNFePronto(nsu=1, schema_xml="procNFe_v4.00.xsd", conteudo_tipo="COMPLETA", xml_original=_xml_nfe_lote(101, "00010110000101", 1000.0)),
            DocumentoNFePronto(nsu=2, schema_xml="procNFe_v4.00.xsd", conteudo_tipo="COMPLETA", xml_original=_xml_nfe_lote(102, "00010210000102", 2500.0)),
            DocumentoNFePronto(nsu=3, schema_xml="resNFe_v1.01.xsd", conteudo_tipo="RESUMO", xml_original=XML_RESUMO_LOTE),
        ],
        novo_ult_nsu=3,
        novo_max_nsu=3,
        cstat="138",
        caminho_banco=banco,
    )

    token = "tok-fase6-nfe"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_ids = client.get("/api/nfe/notas/ids?ambiente=producao", headers=headers)
    assert r_ids.status_code == 200
    todos_ids = r_ids.json()["ids"]
    assert len(todos_ids) == 3

    # 1. Geração síncrona em arquivo valida capa, 2 completas e 1 resumo listado em sem_xml_completo
    saida = tmp_path / "lote_nfe.pdf"
    res = gerar_pdf_lote_nfe_arquivo(
        OpcoesLoteNFe(nota_ids=todos_ids, incluir_capa=True, periodo_nome_arquivo="2026-12"),
        saida,
        banco,
    )
    assert res["geradas"] == 2
    assert res["ignoradas_resumo"] == 1
    assert len(res["sem_xml_completo"]) == 1
    assert saida.exists() and saida.read_bytes().startswith(b"%PDF-")

    # 2. API assíncrona de lote PDF NF-e
    r_ini = client.post(
        "/api/nfe/pdf/lote",
        json={"nota_ids": todos_ids, "ordenar_por": "data", "incluir_capa": True, "periodo": "2026-12"},
        headers=headers,
    )
    assert r_ini.status_code == 200
    job_id = r_ini.json()["job_id"]

    st = {}
    for _ in range(40):
        st = client.get(f"/api/nfe/pdf/lote/{job_id}/status", headers=headers).json()
        if st["status"] in ("CONCLUIDO", "ERRO"):
            break
        time.sleep(0.05)
    assert st["status"] == "CONCLUIDO"
    assert st["geradas"] == 2
    assert st["ignoradas_resumo"] == 1

    r_down = client.get(f"/api/nfe/pdf/lote/{job_id}/baixar", headers=headers)
    assert r_down.status_code == 200
    assert r_down.content.startswith(b"%PDF-")
    assert "TelesysNFe_" in r_down.headers["content-disposition"]

    # 3. Exportação Excel NF-e
    r_xlsx = client.post("/api/nfe/exportacao/excel", json={"nota_ids": todos_ids, "periodo": "2026-12"}, headers=headers)
    assert r_xlsx.status_code == 200
    wb = load_workbook(BytesIO(r_xlsx.content))
    ws = wb["NF-e"]
    assert ws.max_row == 5  # cabeçalho + 3 notas + linha de totais

    # 4. Exportação ZIP XMLs NF-e
    r_zip = client.post("/api/nfe/exportacao/zip", json={"nota_ids": todos_ids, "periodo": "2026-12"}, headers=headers)
    assert r_zip.status_code == 200
    with zipfile.ZipFile(BytesIO(r_zip.content)) as zf:
        assert len(zf.namelist()) == 3

    # 5. Painel resumo NF-e
    r_painel = client.get("/api/nfe/painel/resumo?ambiente=producao&ano=2026", headers=headers)
    assert r_painel.status_code == 200
    assert r_painel.json()["contadores"]["total_completas"] == 2
    assert r_painel.json()["contadores"]["total_resumos"] == 1
