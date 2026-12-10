"""Testes automatizados da Fase 3 CT-e: parser 4.00 (IBS/CBS, papel, sigilo), pasta ERP e API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.empresa_repo import cadastrar_ou_atualizar_empresa
from telesys_nfse.cte.importador_pasta import importar_pasta_erp_cte
from telesys_nfse.cte.parser_cte import parsear_cte, parsear_evento_cte

XML_CTE_FICTICIO = """<?xml version="1.0" encoding="utf-8"?>
<cteProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
  <CTe xmlns="http://www.portalfiscal.inf.br/cte">
    <infCte Id="CTe29261255444333000122570010000012341000012340" versao="4.00">
      <ide>
        <cUF>29</cUF><CFOP>6352</CFOP><natOp>PRESTACAO DE SERVICO DE TRANSPORTE</natOp>
        <mod>57</mod><serie>1</serie><nCT>1234</nCT>
        <dhEmi>2026-12-09T11:00:00-03:00</dhEmi><tpImp>1</tpImp><tpEmis>1</tpEmis><tpAmb>1</tpAmb>
        <tpCTe>0</tpCTe><modal>01</modal><tpServ>0</tpServ>
        <xMunIni>Barreiras</xMunIni><UFIni>BA</UFIni>
        <xMunFim>Sousa</xMunFim><UFFim>PB</UFFim>
        <toma3><toma>3</toma></toma3>
      </ide>
      <emit>
        <CNPJ>55444333000122</CNPJ><IE>221000001</IE>
        <xNome>TRANSPORTADORA FICTICIA LTDA</xNome>
        <enderEmit><xMun>Barreiras</xMun><UF>BA</UF></enderEmit>
      </emit>
      <rem>
        <CNPJ>11222333000181</CNPJ><xNome>REMETENTE FICTICIO LTDA</xNome>
      </rem>
      <dest>
        <CNPJ>99888777000166</CNPJ><xNome>EMPRESA DESTINATARIA TESTE LTDA</xNome>
      </dest>
      <vPrest>
        <vTPrest>4500.00</vTPrest><vRec>4500.00</vRec>
        <Comp><xNome>Frete</xNome><vComp>4500.00</vComp></Comp>
      </vPrest>
      <imp>
        <ICMS><ICMS00><CST>00</CST><vBC>4500.00</vBC><pICMS>12.00</pICMS><vICMS>540.00</vICMS></ICMS00></ICMS>
        <IBSCBS>
          <CST>000</CST><cClassTrib>000001</cClassTrib>
          <gIBSCBS>
            <vBC>3960.00</vBC>
            <gIBSUF><pIBSUF>0.10</pIBSUF><vIBSUF>3.96</vIBSUF></gIBSUF>
            <gIBSMun><pIBSMun>0.00</pIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun>
            <vIBS>3.96</vIBS>
            <gCBS><pCBS>0.90</pCBS><vCBS>35.64</vCBS></gCBS>
          </gIBSCBS>
        </IBSCBS>
      </imp>
      <infCTeNorm>
        <infCarga><vCarga>50000.00</vCarga><proPred>GRAOS</proPred></infCarga>
        <infDoc><infNFe><chave>29261211222333000181550010000007771000007774</chave></infNFe></infDoc>
        <infModal versaoModal="4.00"><rodo><RNTRC>12345678</RNTRC></rodo></infModal>
      </infCTeNorm>
      <autXML><CNPJ>77666555000144</CNPJ></autXML>
    </infCte>
  </CTe>
  <protCTe versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
    <infProt>
      <tpAmb>1</tpAmb><chCTe>29261255444333000122570010000012341000012340</chCTe>
      <dhRecbto>2026-12-09T11:01:00-03:00</dhRecbto><nProt>329260000123456</nProt><cStat>100</cStat>
    </infProt>
  </protCTe>
</cteProc>"""

XML_CTE_SIGILO_TERCEIRO = XML_CTE_FICTICIO.replace(
    "29261211222333000181550010000007771000007774",
    "99999999999999999999999999999999999999999999",
)

XML_EVENTO_CANC_CTE = """<?xml version="1.0" encoding="utf-8"?>
<procEventoCTe versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">
  <eventoCTe versao="4.00">
    <infEvento Id="ID1101112926125544433300012257001000001234100001234001">
      <cOrgao>29</cOrgao><tpAmb>1</tpAmb><CNPJ>55444333000122</CNPJ>
      <chCTe>29261255444333000122570010000012341000012340</chCTe>
      <dhEvento>2026-12-09T12:00:00-03:00</dhEvento>
      <tpEvento>110111</tpEvento><nSeqEvento>1</nSeqEvento>
      <detEvento versaoEvento="4.00">
        <evCancCTe><descEvento>Cancelamento</descEvento><nProt>329260000123456</nProt><xJust>Erro de emissao teste</xJust></evCancCTe>
      </detEvento>
    </infEvento>
  </eventoCTe>
  <retEventoCTe versao="4.00">
    <infEvento><cStat>135</cStat><xEvento>Cancelamento</xEvento><nProt>329260000999999</nProt></infEvento>
  </retEventoCTe>
</procEventoCTe>"""


def test_parser_cte_papel_ibscbs_sigilo_e_evento() -> None:
    d = parsear_cte(XML_CTE_FICTICIO, cnpjs_empresa={"99888777000166"})
    assert d.chave_acesso == "29261255444333000122570010000012341000012340"
    assert d.modelo == "57"
    assert d.numero == "1234"
    assert d.papel_empresa == "TOMADOR"
    assert d.uf_inicio == "BA" and d.uf_fim == "PB"
    assert d.valor_prestacao == 4500.0
    assert d.valor_icms == 540.0
    assert d.valor_ibs == 3.96
    assert d.valor_cbs == 35.64
    assert d.chaves_nfe == ["29261211222333000181550010000007771000007774"]
    assert d.chaves_nfe_ocultas is False

    # Terceiro autorizado com chave mascarada (44 noves — NT 2015.002)
    d_terc = parsear_cte(XML_CTE_SIGILO_TERCEIRO, cnpjs_empresa={"77666555000144"})
    assert d_terc.papel_empresa == "TERCEIRO"
    assert d_terc.chaves_nfe == []
    assert d_terc.chaves_nfe_ocultas is True

    ev = parsear_evento_cte(XML_EVENTO_CANC_CTE)
    assert ev.tp_evento == "110111"
    assert ev.chave_acesso == "29261255444333000122570010000012341000012340"
    assert ev.justificativa == "Erro de emissao teste"


def test_importacao_pasta_erp_cte_reconciliacao_e_api(tmp_path: Path) -> None:
    banco = tmp_path / "telesys_cte_fase3.db"
    executar_migracoes(banco)
    cadastrar_ou_atualizar_empresa("99888777000166", "EMPRESA DESTINATARIA TESTE LTDA", "MATRIZ", True, caminho_banco=banco)

    pasta_erp = tmp_path / "tempus" / "CTe-XML" / "99888777000166" / "2026" / "12-Dez" / "09"
    pasta_erp.mkdir(parents=True)
    # Evento chega ANTES do CT-e (ordem alfabética 'a_' antes de 'b_')
    (pasta_erp / "a_evento_canc.xml").write_text(XML_EVENTO_CANC_CTE, encoding="utf-8")
    (pasta_erp / "b_cte_1234.xml").write_text(XML_CTE_FICTICIO, encoding="utf-8")
    (pasta_erp / "c_nao_cte.xml").write_text("<nfeProc><NFe/></nfeProc>", encoding="utf-8")

    res1 = importar_pasta_erp_cte(
        pasta_raiz=tmp_path / "tempus" / "CTe-XML" / "99888777000166",
        ambiente="producao",
        ano_filtro=2026,
        mes_filtro=12,
        caminho_banco=banco,
    )
    assert res1["ctes_importados"] == 1
    assert res1["eventos_importados"] == 1
    assert res1["ignorados_nao_cte"] == 1

    # Reimportação não duplica nada (SHA-256)
    res2 = importar_pasta_erp_cte(
        pasta_raiz=tmp_path / "tempus" / "CTe-XML" / "99888777000166",
        ambiente="producao",
        ano_filtro=2026,
        mes_filtro=12,
        caminho_banco=banco,
    )
    assert res2["ctes_importados"] == 0
    assert res2["ja_existentes"] == 2

    token = "tok-cte-fase3"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_lista = client.get("/api/cte/notas?ambiente=producao&papel_empresa=TOMADOR&uf_inicio=BA&uf_fim=PB", headers=headers)
    assert r_lista.status_code == 200
    body = r_lista.json()
    assert body["totalizadores"]["quantidade"] == 1
    assert body["totalizadores"]["valor_prestacao"] == 4500.0
    nota = body["itens"][0]
    assert nota["situacao"] == "CANCELADA"  # reconciliado com o evento que chegou antes!
    assert nota["papel_empresa"] == "TOMADOR"

    r_det = client.get(f"/api/cte/notas/{nota['id']}", headers=headers)
    assert r_det.status_code == 200
    assert len(r_det.json()["eventos"]) == 1
    assert len(r_det.json()["nfes_vinculadas"]) == 1

    r_limpar = client.post("/api/cte/limpar", json={"ambiente": "producao"}, headers=headers)
    assert r_limpar.status_code == 200
    assert r_limpar.json()["notas_removidas"] == 1
