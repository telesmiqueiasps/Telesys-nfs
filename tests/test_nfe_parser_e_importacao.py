"""Testes automatizados da Fase 3 NF-e: parser (resumo, completa com IBS/CBS, evento), pasta ERP e API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.nfe.importador_pasta import importar_pasta_erp_nfe
from telesys_nfse.nfe.parser_nfe import (
    extrair_detalhes_completos_nfe,
    parsear_evento_nfe,
    parsear_nfe_completa,
    parsear_resumo_nfe,
)

CHAVE_EXEMPLO = "25261211222333000181550010000012341000012345"

XML_RESUMO = f"""<?xml version="1.0" encoding="utf-8"?>
<resNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">
  <chNFe>{CHAVE_EXEMPLO}</chNFe>
  <CNPJ>11222333000181</CNPJ>
  <xNome>FORNECEDOR EXEMPLO LTDA</xNome>
  <IE>160000001</IE>
  <dhEmi>2026-12-09T10:15:00-03:00</dhEmi>
  <tpNF>1</tpNF>
  <vNF>1500.00</vNF>
  <dhRecbto>2026-12-09T10:16:00-03:00</dhRecbto>
  <nProt>125260000000001</nProt>
  <cSitNFe>1</cSitNFe>
</resNFe>"""

XML_COMPLETA = f"""<?xml version="1.0" encoding="utf-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe>
    <infNFe Id="NFe{CHAVE_EXEMPLO}" versao="4.00">
      <ide>
        <natOp>VENDA DE MERCADORIA</natOp>
        <mod>55</mod><serie>1</serie><nNF>1234</nNF>
        <dhEmi>2026-12-09T10:15:00-03:00</dhEmi><tpNF>1</tpNF>
      </ide>
      <emit>
        <CNPJ>11222333000181</CNPJ><xNome>FORNECEDOR EXEMPLO LTDA</xNome>
        <enderEmit><xMun>Sousa</xMun><UF>PB</UF></enderEmit>
        <IE>160000001</IE>
      </emit>
      <dest>
        <CNPJ>07424022000128</CNPJ><xNome>DESTINATARIO TESTE LTDA</xNome>
        <enderDest><xMun>Sousa</xMun><UF>PB</UF></enderDest>
      </dest>
      <det nItem="1">
        <prod>
          <cProd>P001</cProd><xProd>RACAO PREMIUM 20KG</xProd>
          <NCM>23099010</NCM><CFOP>5102</CFOP><uCom>SC</uCom>
          <qCom>10.0000</qCom><vUnCom>150.00</vUnCom><vProd>1500.00</vProd>
        </prod>
      </det>
      <total>
        <ICMSTot>
          <vProd>1500.00</vProd><vFrete>0.00</vFrete><vDesc>0.00</vDesc>
          <vICMS>270.00</vICMS><vIPI>30.00</vIPI><vNF>1500.00</vNF>
        </ICMSTot>
        <IBSCBSTot>
          <vBCIBSCBS>1500.00</vBCIBSCBS>
          <gIBS><vIBS>15.75</vIBS></gIBS>
          <gCBS><vCBS>13.20</vCBS></gCBS>
        </IBSCBSTot>
      </total>
      <infAdic><infCpl>Documento ficticio para testes.</infCpl></infAdic>
    </infNFe>
  </NFe>
  <protNFe versao="4.00">
    <infProt>
      <chNFe>{CHAVE_EXEMPLO}</chNFe><nProt>125260000000001</nProt><cStat>100</cStat>
    </infProt>
  </protNFe>
</nfeProc>"""

XML_EVENTO_CANC = f"""<?xml version="1.0" encoding="utf-8"?>
<procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00">
  <evento versao="1.00">
    <infEvento Id="ID110111{CHAVE_EXEMPLO}01">
      <cOrgao>25</cOrgao><chNFe>{CHAVE_EXEMPLO}</chNFe>
      <dhEvento>2026-12-09T11:00:00-03:00</dhEvento>
      <tpEvento>110111</tpEvento><nSeqEvento>1</nSeqEvento>
      <detEvento versao="1.00">
        <descEvento>Cancelamento</descEvento>
        <xJust>Erro de faturamento ficticio para teste</xJust>
      </detEvento>
    </infEvento>
  </evento>
  <retEvento versao="1.00">
    <infEvento><nProt>125260000000099</nProt><xEvento>Cancelamento registrado</xEvento></infEvento>
  </retEvento>
</procEventoNFe>"""


def test_parsers_nfe_resumo_completa_ibscbs_e_evento() -> None:
    res = parsear_resumo_nfe(XML_RESUMO)
    assert res.chave_acesso == CHAVE_EXEMPLO
    assert res.numero == "1234"
    assert res.serie == "1"
    assert res.tem_xml_completo is False
    assert res.valor_total == 1500.00

    comp = parsear_nfe_completa(XML_COMPLETA)
    assert comp.tem_xml_completo is True
    assert comp.valor_icms == 270.00
    assert comp.valor_ipi == 30.00
    assert comp.valor_ibs == 15.75
    assert comp.valor_cbs == 13.20
    assert comp.uf_emitente == "PB"

    det = extrair_detalhes_completos_nfe(XML_COMPLETA)
    assert det["somente_resumo"] is False
    assert len(det["itens"]) == 1
    assert det["itens"][0]["descricao"] == "RACAO PREMIUM 20KG"

    ev = parsear_evento_nfe(XML_EVENTO_CANC)
    assert ev.tp_evento == "110111"
    assert "Erro de faturamento" in ev.justificativa


def test_importacao_pasta_erp_recursiva_eventos_e_api_nfe(tmp_path: Path) -> None:
    banco = tmp_path / "nfe_pasta.db"
    executar_migracoes(banco)

    # Simula estrutura exata do Tempus ERP: <raiz>/<CNPJ>/2026/12-Dez/09/*.xml
    pasta_dia = tmp_path / "NFe-XML" / "07424022000128" / "2026" / "12-Dez" / "09"
    pasta_dia.mkdir(parents=True)

    # Evento chega junto + resumo + completa + um CT-e que deve ser ignorado
    (pasta_dia / "01_evento_canc.xml").write_text(XML_EVENTO_CANC, encoding="utf-8")
    (pasta_dia / "02_resumo.xml").write_text(XML_RESUMO, encoding="utf-8")
    (pasta_dia / "03_completa.xml").write_text(XML_COMPLETA, encoding="utf-8")
    (pasta_dia / "04_cte_ignorar.xml").write_text("<cteProc><CTe/></cteProc>", encoding="utf-8")

    res1 = importar_pasta_erp_nfe(
        pasta_raiz=tmp_path / "NFe-XML",
        ambiente="producao",
        ano_filtro=2026,
        mes_filtro=12,
        caminho_banco=banco,
    )
    assert res1["arquivos_verificados"] == 4
    assert res1["notas_importadas"] == 2  # resumo + completa (mesma chave, promove para completa)
    assert res1["eventos_importados"] == 1
    assert res1["ignorados"] == 1  # CT-e ignorado

    # Reimportação não duplica nada
    res2 = importar_pasta_erp_nfe(
        pasta_raiz=tmp_path / "NFe-XML",
        ambiente="producao",
        ano_filtro=2026,
        mes_filtro=12,
        caminho_banco=banco,
    )
    assert res2["documentos_novos"] == 0

    # Consulta via API /api/nfe/*
    token = "token-nfe-f3"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    r_lista = client.get("/api/nfe/notas?ambiente=producao&mes_ano=2026-12", headers=headers)
    assert r_lista.status_code == 200
    body = r_lista.json()
    assert body["totalizadores"]["quantidade"] == 1
    nota = body["itens"][0]
    assert nota["tem_xml_completo"] is True
    assert nota["situacao"] == "CANCELADA"  # evento 110111 aplicado mesmo chegando antes!
    assert nota["valor_ibs"] == 15.75
    assert nota["valor_cbs"] == 13.20

    r_anual = client.get("/api/nfe/notas/resumo-anual?ambiente=producao&ano=2026", headers=headers)
    assert r_anual.status_code == 200
    assert r_anual.json()["meses"][11]["quantidade"] == 1  # Dezembro

    r_det = client.get(f"/api/nfe/notas/{nota['id']}", headers=headers)
    assert r_det.status_code == 200
    assert len(r_det.json()["detalhes_xml"]["itens"]) == 1
    assert len(r_det.json()["eventos"]) == 1

    # Limpeza da base NF-e do ambiente remove notas/eventos/XMLs sem afetar NFS-e
    r_limpar = client.post("/api/nfe/limpar", json={"ambiente": "producao"}, headers=headers)
    assert r_limpar.status_code == 200
    assert r_limpar.json()["notas_removidas"] == 1
    assert r_limpar.json()["eventos_removidos"] == 1
    r_pos = client.get("/api/nfe/notas?ambiente=producao", headers=headers)
    assert r_pos.json()["totalizadores"]["quantidade"] == 0
