"""Testes automatizados da Fase 5 NF-e: geração de DANFE modelo 55 (MOC + NT 2026.010 v1.10)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.nfe_repo import DocumentoNFePronto, gravar_lote_nfe_atomico
from telesys_nfse.nfe.parser_nfe import ErroParserNFe
from telesys_nfse.pdf.danfe import gerar_danfe_pdf_bytes


def _montar_xml_nfe_ficticio(qtd_itens: int = 1, tp_amb: str = "1") -> str:
    itens_xml = []
    for i in range(1, qtd_itens + 1):
        itens_xml.append(
            f"""
            <det nItem="{i}">
              <prod>
                <cProd>P{i:04d}</cProd>
                <xProd>PRODUTO FICTICIO DE TESTE NUMERO {i} PARA PAGINACAO DANFE</xProd>
                <NCM>12072900</NCM>
                <CFOP>6101</CFOP>
                <uCom>UN</uCom>
                <qCom>10.0000</qCom>
                <vUnCom>25.5000</vUnCom>
                <vProd>255.00</vProd>
              </prod>
              <imposto>
                <ICMS>
                  <ICMS00>
                    <orig>0</orig>
                    <CST>00</CST>
                    <modBC>3</modBC>
                    <vBC>255.00</vBC>
                    <pICMS>18.00</pICMS>
                    <vICMS>45.90</vICMS>
                  </ICMS00>
                </ICMS>
                <IBSCBS>
                  <CST>000</CST>
                  <cClassTrib>000001</cClassTrib>
                  <gIBSCBS>
                    <vBC>255.00</vBC>
                    <gIBSUF><pIBSUF>0.10</pIBSUF><vIBSUF>0.26</vIBSUF></gIBSUF>
                    <gIBSMun><pIBSMun>0.00</pIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun>
                    <gCBS><pCBS>0.90</pCBS><vCBS>2.30</vCBS></gCBS>
                  </gIBSCBS>
                </IBSCBS>
              </imposto>
            </det>
            """
        )

    v_prod = 255.0 * qtd_itens
    v_icms = 45.9 * qtd_itens
    v_ibs = 0.26 * qtd_itens
    v_cbs = 2.30 * qtd_itens

    return f"""<?xml version="1.0" encoding="utf-8"?>
<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe xmlns="http://www.portalfiscal.inf.br/nfe">
    <infNFe versao="4.00" Id="NFe25261211222333000181550010000007771000007774">
      <ide>
        <cUF>25</cUF>
        <natOp>VENDA DE MERCADORIA</natOp>
        <mod>55</mod>
        <serie>1</serie>
        <nNF>777</nNF>
        <dhEmi>2026-12-09T10:00:00-03:00</dhEmi>
        <dhSaiEnt>2026-12-09T11:30:00-03:00</dhSaiEnt>
        <tpNF>1</tpNF>
        <tpAmb>{tp_amb}</tpAmb>
      </ide>
      <emit>
        <CNPJ>11222333000181</CNPJ>
        <xNome>FORNECEDOR FICTICIO LTDA</xNome>
        <enderEmit>
          <xLgr>RUA MODELO</xLgr>
          <nro>100</nro>
          <xBairro>CENTRO</xBairro>
          <xMun>JOAO PESSOA</xMun>
          <UF>PB</UF>
          <CEP>58000000</CEP>
          <fone>8330000000</fone>
        </enderEmit>
        <IE>160000001</IE>
        <CRT>3</CRT>
      </emit>
      <dest>
        <CNPJ>99888777000166</CNPJ>
        <xNome>DESTINATARIO FICTICIO SA</xNome>
        <enderDest>
          <xLgr>AV TESTE</xLgr>
          <nro>200</nro>
          <xBairro>DISTRITO</xBairro>
          <xMun>SOUSA</xMun>
          <UF>PB</UF>
          <CEP>58800000</CEP>
        </enderDest>
        <IE>161111111</IE>
      </dest>
      {''.join(itens_xml)}
      <total>
        <ICMSTot>
          <vBC>{v_prod:.2f}</vBC>
          <vICMS>{v_icms:.2f}</vICMS>
          <vBCST>0.00</vBCST>
          <vST>0.00</vST>
          <vProd>{v_prod:.2f}</vProd>
          <vFrete>0.00</vFrete>
          <vSeg>0.00</vSeg>
          <vDesc>0.00</vDesc>
          <vII>0.00</vII>
          <vIPI>0.00</vIPI>
          <vPIS>0.00</vPIS>
          <vCOFINS>0.00</vCOFINS>
          <vOutro>0.00</vOutro>
          <vNF>{v_prod:.2f}</vNF>
          <vTotTrib>{v_icms:.2f}</vTotTrib>
        </ICMSTot>
        <IBSCBSTot>
          <gIBS>
            <gIBSUF><vIBSUF>{v_ibs:.2f}</vIBSUF></gIBSUF>
            <gIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun>
            <vIBS>{v_ibs:.2f}</vIBS>
          </gIBS>
          <gCBS>
            <vCBS>{v_cbs:.2f}</vCBS>
          </gCBS>
        </IBSCBSTot>
        <vNFTot>{v_prod:.2f}</vNFTot>
      </total>
      <transp>
        <modFrete>1</modFrete>
        <transporta>
          <CNPJ>55444333000122</CNPJ>
          <xNome>TRANSPORTADORA FICTICIA LTDA</xNome>
          <xEnder>ROD BR 230 KM 10</xEnder>
          <xMun>CAMPINA GRANDE</xMun>
          <UF>PB</UF>
        </transporta>
        <vol>
          <qVol>5</qVol>
          <esp>CAIXAS</esp>
          <pesoL>50.000</pesoL>
          <pesoB>55.000</pesoB>
        </vol>
      </transp>
      <cobr>
        <dup><nDup>001</nDup><dVenc>2027-01-09</dVenc><vDup>{v_prod:.2f}</vDup></dup>
      </cobr>
      <infAdic>
        <infCpl>Documento ficticio gerado para validacao automatizada do DANFE.</infCpl>
      </infAdic>
    </infNFe>
  </NFe>
  <protNFe versao="4.00">
    <infProt>
      <tpAmb>{tp_amb}</tpAmb>
      <chNFe>25261211222333000181550010000007771000007774</chNFe>
      <dhRecbto>2026-12-09T10:01:00-03:00</dhRecbto>
      <nProt>125260000777001</nProt>
      <cStat>100</cStat>
      <xMotivo>Autorizado o uso da NF-e</xMotivo>
    </infProt>
  </protNFe>
</nfeProc>"""


XML_RESUMO_FICTICIO = """<?xml version="1.0" encoding="utf-8"?>
<resNFe versao="1.01" xmlns="http://www.portalfiscal.inf.br/nfe">
  <chNFe>25261211222333000181550010000008881000008885</chNFe>
  <CNPJ>11222333000181</CNPJ>
  <xNome>FORNECEDOR RESUMO LTDA</xNome>
  <dhEmi>2026-12-09T10:00:00-03:00</dhEmi>
  <tpNF>1</tpNF>
  <vNF>120.00</vNF>
  <cSitNFe>1</cSitNFe>
</resNFe>"""


def test_geracao_danfe_individual_multipagina_e_cancelada() -> None:
    # 1. Nota simples com IBS/CBS
    pdf_simples = gerar_danfe_pdf_bytes(_montar_xml_nfe_ficticio(qtd_itens=2))
    assert pdf_simples.startswith(b"%PDF-")
    assert len(pdf_simples) > 3000
    assert pdf_simples.count(b"/Type /Page") >= 1

    # 2. Nota com muitos itens deve paginar automaticamente em 2+ folhas
    pdf_multi = gerar_danfe_pdf_bytes(_montar_xml_nfe_ficticio(qtd_itens=45))
    assert pdf_multi.startswith(b"%PDF-")
    # Contagem de páginas (/Type /Page mas não /Type /Pages)
    paginas = pdf_multi.count(b"/Type /Page\n") + pdf_multi.count(b"/Type /Page ") + pdf_multi.count(b"/Type /Page\r")
    assert paginas >= 2

    # 3. Nota cancelada e homologação geram normalmente com marca d'água
    pdf_canc = gerar_danfe_pdf_bytes(
        _montar_xml_nfe_ficticio(qtd_itens=1, tp_amb="2"),
        situacao="CANCELADA",
        eventos=[{"tp_evento": "110111", "descricao": "Cancelamento", "protocolo": "999"}],
    )
    assert pdf_canc.startswith(b"%PDF-")

    # 4. Resumo (resNFe) não pode gerar DANFE
    with pytest.raises(ErroParserNFe):
        gerar_danfe_pdf_bytes(XML_RESUMO_FICTICIO)


def test_api_download_danfe_individual_e_bloqueio_resumo(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_danfe.db"
    executar_migracoes(banco)

    gravar_lote_nfe_atomico(
        ambiente="producao",
        cnpj_consulta="99888777000166",
        documentos=[
            DocumentoNFePronto(
                nsu=10,
                schema_xml="procNFe_v4.00.xsd",
                conteudo_tipo="COMPLETA",
                xml_original=_montar_xml_nfe_ficticio(qtd_itens=2),
            ),
            DocumentoNFePronto(
                nsu=11,
                schema_xml="resNFe_v1.01.xsd",
                conteudo_tipo="RESUMO",
                xml_original=XML_RESUMO_FICTICIO,
            ),
        ],
        novo_ult_nsu=11,
        novo_max_nsu=11,
        cstat="138",
        caminho_banco=banco,
    )

    token = "tok-danfe-teste"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_lista = client.get("/api/nfe/notas?ambiente=producao", headers=headers)
    assert r_lista.status_code == 200
    itens = r_lista.json()["itens"]
    completa = next(i for i in itens if i["tem_xml_completo"])
    resumo = next(i for i in itens if not i["tem_xml_completo"])

    r_pdf = client.get(f"/api/nfe/pdf/danfe/{completa['id']}", headers=headers)
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF-")

    r_resumo = client.get(f"/api/nfe/pdf/danfe/{resumo['id']}", headers=headers)
    assert r_resumo.status_code == 400
    assert "resumo" in r_resumo.json()["detail"].lower()
