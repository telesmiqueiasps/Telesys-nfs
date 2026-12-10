"""Testes automatizados da Fase 5 CT-e: lote DACTE PDF único, Excel, ZIP e Painel."""

from __future__ import annotations

import time
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.cte_repo import DocumentoCTePronto, gravar_lote_cte_atomico
from telesys_nfse.pdf.lote_cte import (
    OpcoesLoteCTe,
    gerar_pdf_lote_cte_arquivo,
    sugerir_nome_arquivo_lote_cte,
)


def _xml_cte_lote(numero: int, sufixo: str, valor: float, modelo: str = "57") -> str:
    chave = f"29261255444333000122{modelo}00100000{sufixo:0>14}"[:44]
    return f"""<?xml version="1.0" encoding="utf-8"?>
<cteProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
  <CTe xmlns="http://www.portalfiscal.inf.br/cte">
    <infCte Id="CTe{chave}" versao="4.00">
      <ide>
        <cUF>29</cUF><CFOP>6352</CFOP><natOp>TRANSPORTE</natOp>
        <mod>{modelo}</mod><serie>1</serie><nCT>{numero}</nCT>
        <dhEmi>2026-12-09T11:00:00-03:00</dhEmi><tpImp>1</tpImp><tpEmis>1</tpEmis><tpAmb>1</tpAmb>
        <tpCTe>0</tpCTe><modal>01</modal><tpServ>0</tpServ>
        <xMunIni>Barreiras</xMunIni><UFIni>BA</UFIni>
        <xMunFim>Sousa</xMunFim><UFFim>PB</UFFim>
        <toma3><toma>3</toma></toma3>
      </ide>
      <emit>
        <CNPJ>55444333000122</CNPJ><IE>221000001</IE>
        <xNome>TRANSPORTADORA LOTE {numero} LTDA</xNome>
        <enderEmit><xLgr>ROD BR 020</xLgr><nro>1</nro><xBairro>CENTRO</xBairro><xMun>Barreiras</xMun><UF>BA</UF><CEP>47800000</CEP></enderEmit>
      </emit>
      <rem><CNPJ>11222333000181</CNPJ><xNome>REMETENTE LOTE LTDA</xNome></rem>
      <dest><CNPJ>99888777000166</CNPJ><xNome>DESTINATARIO LOTE LTDA</xNome></dest>
      <vPrest>
        <vTPrest>{valor:.2f}</vTPrest><vRec>{valor:.2f}</vRec>
        <Comp><xNome>Frete</xNome><vComp>{valor:.2f}</vComp></Comp>
      </vPrest>
      <imp>
        <ICMS><ICMS00><CST>00</CST><vBC>{valor:.2f}</vBC><pICMS>12.00</pICMS><vICMS>{valor*0.12:.2f}</vICMS></ICMS00></ICMS>
      </imp>
      <infCTeNorm>
        <infCarga><vCarga>10000.00</vCarga><proPred>GRAOS</proPred></infCarga>
        <infModal versaoModal="4.00"><rodo><RNTRC>12345678</RNTRC></rodo></infModal>
      </infCTeNorm>
    </infCte>
  </CTe>
  <protCTe versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
    <infProt><tpAmb>1</tpAmb><chCTe>{chave}</chCTe><dhRecbto>2026-12-09T11:01:00-03:00</dhRecbto><nProt>32926000000{numero}</nProt><cStat>100</cStat></infProt>
  </protCTe>
</cteProc>"""


def test_nome_sugerido_lote_cte() -> None:
    assert sugerir_nome_arquivo_lote_cte("07.424.022/0001-28", "2026-12") == "TelesysCTe_07424022000128_2026-12.pdf"


def test_lote_dacte_exportacoes_e_painel_cte(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_lote_cte.db"
    executar_migracoes(banco)

    gravar_lote_cte_atomico(
        ambiente="producao",
        cnpj_consulta="99888777000166",
        documentos=[
            DocumentoCTePronto(nsu=1, schema_xml="procCTe_v4.00.xsd", conteudo_tipo="CTE", xml_original=_xml_cte_lote(301, "00030110000301", 1200.0)),
            DocumentoCTePronto(nsu=2, schema_xml="procCTe_v4.00.xsd", conteudo_tipo="CTE", xml_original=_xml_cte_lote(302, "00030210000302", 1800.0)),
            DocumentoCTePronto(nsu=3, schema_xml="procCTeOS_v4.00.xsd", conteudo_tipo="CTE", xml_original=_xml_cte_lote(303, "00030310000303", 500.0, modelo="67")),
        ],
        novo_ult_nsu=3,
        novo_max_nsu=3,
        cstat="138",
        caminho_banco=banco,
    )

    token = "tok-cte-fase5"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_ids = client.get("/api/cte/notas/ids?ambiente=producao", headers=headers)
    assert r_ids.status_code == 200
    todos_ids = r_ids.json()["ids"]
    assert len(todos_ids) == 3

    # 1. Geração direta valida 2 DACTEs gerados + 1 modelo 67 reportado em falhas
    saida = tmp_path / "lote_cte.pdf"
    res = gerar_pdf_lote_cte_arquivo(
        OpcoesLoteCTe(nota_ids=todos_ids, incluir_capa=True, periodo_nome_arquivo="2026-12"),
        saida,
        banco,
    )
    assert res["geradas"] == 2
    assert len(res["falhas"]) == 1
    assert "67" in res["falhas"][0]["erro"]
    assert saida.exists() and saida.read_bytes().startswith(b"%PDF-")

    # 2. API assíncrona de lote DACTE
    r_ini = client.post(
        "/api/cte/pdf/lote",
        json={"nota_ids": todos_ids, "ordenar_por": "data", "incluir_capa": True, "periodo": "2026-12"},
        headers=headers,
    )
    assert r_ini.status_code == 200
    job_id = r_ini.json()["job_id"]

    st = {}
    for _ in range(40):
        st = client.get(f"/api/cte/pdf/lote/{job_id}/status", headers=headers).json()
        if st["status"] in ("CONCLUIDO", "ERRO"):
            break
        time.sleep(0.05)
    assert st["status"] == "CONCLUIDO"
    assert st["geradas"] == 2

    r_down = client.get(f"/api/cte/pdf/lote/{job_id}/baixar", headers=headers)
    assert r_down.status_code == 200
    assert r_down.content.startswith(b"%PDF-")
    assert "TelesysCTe_" in r_down.headers["content-disposition"]

    # 3. Exportação Excel CT-e
    r_xlsx = client.post("/api/cte/exportacao/excel", json={"nota_ids": todos_ids, "periodo": "2026-12"}, headers=headers)
    assert r_xlsx.status_code == 200
    wb = load_workbook(BytesIO(r_xlsx.content))
    ws = wb["CT-e"]
    assert ws.max_row == 5  # cabeçalho + 3 CT-e + totais

    # 4. Exportação ZIP XMLs CT-e
    r_zip = client.post("/api/cte/exportacao/zip", json={"nota_ids": todos_ids, "periodo": "2026-12"}, headers=headers)
    assert r_zip.status_code == 200
    with zipfile.ZipFile(BytesIO(r_zip.content)) as zf:
        assert len(zf.namelist()) == 3

    # 5. Painel resumo CT-e
    r_painel = client.get("/api/cte/painel/resumo?ambiente=producao&ano=2026", headers=headers)
    assert r_painel.status_code == 200
    assert r_painel.json()["contadores"]["total_notas"] == 3
    assert r_painel.json()["contadores"]["total_outros_modelos"] == 1
