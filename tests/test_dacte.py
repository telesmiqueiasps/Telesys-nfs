"""Testes automatizados da Fase 4 CT-e: geração de DACTE modelo 57 (MOC + NT 2026.002)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.cte_repo import DocumentoCTePronto, gravar_lote_cte_atomico
from telesys_nfse.cte.parser_cte import ErroParserCTe
from telesys_nfse.pdf.dacte import gerar_dacte_pdf_bytes


def _xml_cte_dacte(qtd_nfes: int = 1, modelo: str = "57", tp_amb: str = "1") -> str:
    nfes = "".join(
        f"<infNFe><chave>2926121122233300018155001000000{i:03d}100000{i:03d}4</chave></infNFe>"
        for i in range(1, qtd_nfes + 1)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<cteProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
  <CTe xmlns="http://www.portalfiscal.inf.br/cte">
    <infCte Id="CTe29261255444333000122{modelo}0010000020001000020000" versao="4.00">
      <ide>
        <cUF>29</cUF><CFOP>6352</CFOP><natOp>PRESTACAO DE SERVICO DE TRANSPORTE</natOp>
        <mod>{modelo}</mod><serie>1</serie><nCT>2000</nCT>
        <dhEmi>2026-12-09T11:00:00-03:00</dhEmi><tpImp>1</tpImp><tpEmis>1</tpEmis><tpAmb>{tp_amb}</tpAmb>
        <tpCTe>0</tpCTe><modal>01</modal><tpServ>0</tpServ>
        <xMunIni>Barreiras</xMunIni><UFIni>BA</UFIni>
        <xMunFim>Sousa</xMunFim><UFFim>PB</UFFim>
        <toma3><toma>3</toma></toma3>
      </ide>
      <compl>
        <ObsCont xCampo="Lei Transparencia"><xTexto>Tributos aproximados R$ 300,00</xTexto></ObsCont>
      </compl>
      <emit>
        <CNPJ>55444333000122</CNPJ><IE>221000001</IE>
        <xNome>TRANSPORTADORA FICTICIA DACTE LTDA</xNome>
        <enderEmit><xLgr>ROD BR 020</xLgr><nro>100</nro><xBairro>CENTRO</xBairro><xMun>Barreiras</xMun><UF>BA</UF><CEP>47800000</CEP></enderEmit>
      </emit>
      <rem>
        <CNPJ>11222333000181</CNPJ><xNome>REMETENTE FICTICIO LTDA</xNome>
        <enderReme><xLgr>RUA A</xLgr><nro>10</nro><xBairro>CENTRO</xBairro><xMun>Barreiras</xMun><UF>BA</UF><CEP>47800000</CEP></enderReme>
      </rem>
      <dest>
        <CNPJ>99888777000166</CNPJ><xNome>DESTINATARIO FICTICIO LTDA</xNome>
        <enderDest><xLgr>AV B</xLgr><nro>20</nro><xBairro>CENTRO</xBairro><xMun>Sousa</xMun><UF>PB</UF><CEP>58800000</CEP></enderDest>
      </dest>
      <vPrest>
        <vTPrest>2500.00</vTPrest><vRec>2500.00</vRec>
        <Comp><xNome>Frete</xNome><vComp>2500.00</vComp></Comp>
      </vPrest>
      <imp>
        <ICMS><ICMS00><CST>00</CST><vBC>2500.00</vBC><pICMS>12.00</pICMS><vICMS>300.00</vICMS></ICMS00></ICMS>
        <IBSCBS>
          <CST>000</CST><cClassTrib>000001</cClassTrib>
          <gIBSCBS>
            <vBC>2200.00</vBC>
            <gIBSUF><pIBSUF>0.10</pIBSUF><vIBSUF>2.20</vIBSUF></gIBSUF>
            <gIBSMun><pIBSMun>0.00</pIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun>
            <vIBS>2.20</vIBS>
            <gCBS><pCBS>0.90</pCBS><vCBS>19.80</vCBS></gCBS>
          </gIBSCBS>
        </IBSCBS>
      </imp>
      <infCTeNorm>
        <infCarga>
          <vCarga>20000.00</vCarga><proPred>GRAOS</proPred>
          <infQ><cUnid>01</cUnid><tpMed>PESO BRUTO</tpMed><qCarga>15000.0000</qCarga></infQ>
        </infCarga>
        <infDoc>{nfes}</infDoc>
        <infModal versaoModal="4.00"><rodo><RNTRC>12345678</RNTRC></rodo></infModal>
      </infCTeNorm>
    </infCte>
    <infCTeSupl>
      <qrCodCTe>https://dfe-portal.svrs.rs.gov.br/cte/qrCode?chCTe=29261255444333000122570010000020001000020000&amp;tpAmb={tp_amb}</qrCodCTe>
    </infCTeSupl>
  </CTe>
  <protCTe versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
    <infProt>
      <tpAmb>{tp_amb}</tpAmb><chCTe>29261255444333000122{modelo}0010000020001000020000</chCTe>
      <dhRecbto>2026-12-09T11:01:00-03:00</dhRecbto><nProt>329260000200001</nProt><cStat>100</cStat>
    </infProt>
  </protCTe>
</cteProc>"""


def test_geracao_dacte_individual_multipagina_cancelada_e_modelo67() -> None:
    # 1. DACTE simples com IBS/CBS e QR Code
    pdf_1 = gerar_dacte_pdf_bytes(_xml_cte_dacte(qtd_nfes=2))
    assert pdf_1.startswith(b"%PDF-")
    assert len(pdf_1) > 4000

    # 2. DACTE com muitos documentos originários pagina automaticamente em 2+ folhas
    pdf_multi = gerar_dacte_pdf_bytes(_xml_cte_dacte(qtd_nfes=45))
    assert pdf_multi.startswith(b"%PDF-")
    paginas = pdf_multi.count(b"/Type /Page\n") + pdf_multi.count(b"/Type /Page ") + pdf_multi.count(b"/Type /Page\r")
    assert paginas >= 2

    # 3. Cancelada e Homologação
    pdf_canc = gerar_dacte_pdf_bytes(
        _xml_cte_dacte(qtd_nfes=1, tp_amb="2"),
        situacao="CANCELADA",
        eventos=[{"tp_evento": "110111", "descricao": "Cancelamento", "protocolo": "999"}],
    )
    assert pdf_canc.startswith(b"%PDF-")

    # 4. Modelo 67 (CT-e OS) recusa DACTE modelo 57 com mensagem clara
    with pytest.raises(ErroParserCTe):
        gerar_dacte_pdf_bytes(_xml_cte_dacte(qtd_nfes=1, modelo="67"))


def test_api_download_dacte_individual(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_dacte.db"
    executar_migracoes(banco)

    gravar_lote_cte_atomico(
        ambiente="producao",
        cnpj_consulta="99888777000166",
        documentos=[
            DocumentoCTePronto(
                nsu=1,
                schema_xml="procCTe_v4.00.xsd",
                conteudo_tipo="CTE",
                xml_original=_xml_cte_dacte(qtd_nfes=1),
            )
        ],
        novo_ult_nsu=1,
        novo_max_nsu=1,
        cstat="138",
        caminho_banco=banco,
    )

    token = "tok-dacte-teste"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_lista = client.get("/api/cte/notas?ambiente=producao", headers=headers)
    assert r_lista.status_code == 200
    cte_id = r_lista.json()["itens"][0]["id"]

    r_pdf = client.get(f"/api/cte/pdf/dacte/{cte_id}", headers=headers)
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF-")
