"""Testes automatizados da Fase 3: parser XML (NFS-e e eventos), filtros, totalizadores e API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.sync_repo import DocumentoPronto, gravar_lote_atomico
from telesys_nfse.xml.parser_eventos import parsear_evento_xml
from telesys_nfse.xml.parser_nfse import extrair_detalhes_completos_nfse, parsear_nfse_xml

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
XML_NFSE_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "nfse_ficticia.xml"
XML_EVENTO_EXEMPLO = RAIZ_PROJETO / "Docs" / "exemplos" / "evento_cancelamento_ficticio.xml"


def _xml_nfse_completo_ibs_cbs(
    *,
    chave: str,
    numero: str,
    competencia: str,
    emissao: str,
    cnpj_prest: str,
    nome_prest: str,
    cnpj_toma: str,
    nome_toma: str,
    v_serv: str = "1000.00",
    v_iss: str = "50.00",
    tp_ret_iss: str = "2",
    v_ret_total: str = "115.00",
    v_liq: str = "885.00",
    v_ibs: str = "10.50",
    v_cbs: str = "8.80",
    municipio: str = "São Paulo",
    uf: str = "SP",
) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<NFSe versao="1.01" xmlns="http://www.sped.fazenda.gov.br/nfse">
  <infNFSe Id="NFS{chave}">
    <xLocEmi>{municipio}</xLocEmi>
    <xLocPrestacao>{municipio}</xLocPrestacao>
    <nNFSe>{numero}</nNFSe>
    <cLocIncid>3550308</cLocIncid>
    <xLocIncid>{municipio}</xLocIncid>
    <dhProc>{emissao}</dhProc>
    <emit>
      <CNPJ>{cnpj_prest}</CNPJ>
      <xNome>{nome_prest}</xNome>
      <enderNac><cMun>3550308</cMun><UF>{uf}</UF></enderNac>
    </emit>
    <valores>
      <vBC>{v_serv}</vBC>
      <pAliqAplic>5.00</pAliqAplic>
      <vISSQN>{v_iss}</vISSQN>
      <vTotalRet>{v_ret_total}</vTotalRet>
      <vLiq>{v_liq}</vLiq>
    </valores>
    <IBSCBS>
      <totCIBS>
        <vTotNF>{v_serv}</vTotNF>
        <gIBS><vIBSTot>{v_ibs}</vIBSTot></gIBS>
        <gCBS><vCBS>{v_cbs}</vCBS></gCBS>
      </totCIBS>
    </IBSCBS>
    <DPS versao="1.01">
      <infDPS Id="DPS{chave}">
        <dhEmi>{emissao}</dhEmi>
        <serie>1</serie>
        <nDPS>{numero}</nDPS>
        <dCompet>{competencia}</dCompet>
        <prest><CNPJ>{cnpj_prest}</CNPJ></prest>
        <toma><CNPJ>{cnpj_toma}</CNPJ><xNome>{nome_toma}</xNome></toma>
        <serv>
          <cServ>
            <cTribNac>010101</cTribNac>
            <xDescServ>Consultoria em tecnologia da informacao</xDescServ>
          </cServ>
        </serv>
        <valores>
          <vServPrest><vServ>{v_serv}</vServ></vServPrest>
          <trib>
            <tribMun><tribISSQN>1</tribISSQN><tpRetISSQN>{tp_ret_iss}</tpRetISSQN></tribMun>
            <tribFed><vRetIRRF>15.00</vRetIRRF><vRetCSLL>50.00</vRetCSLL></tribFed>
          </trib>
        </valores>
      </infDPS>
    </DPS>
  </infNFSe>
</NFSe>"""


def test_parser_nfse_exemplo_oficial() -> None:
    xml = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")

    # Como tomadora (recebida)
    dados = parsear_nfse_xml(xml, cnpjs_empresa={"99888777000100"})
    assert dados.chave_acesso == "21113002211222333000181000000000000126030000000010"
    assert dados.numero == "1"
    assert dados.competencia == "2026-03-03"
    assert dados.cnpj_prestador == "11222333000181"
    assert dados.nome_prestador == "PRESTADOR FICTICIO LTDA"
    assert dados.cnpj_tomador == "99888777000100"
    assert dados.nome_tomador == "TOMADOR FICTICIO LTDA"
    assert dados.papel_empresa == "TOMADORA"
    assert dados.municipio == "São Luís"
    assert dados.uf == "MA"
    assert dados.valor_servicos == 51.60
    assert dados.valor_liquido == 51.60
    assert dados.iss_retido is False

    # Como emitente (mesma nota vista sob a ótica do prestador)
    dados_emit = parsear_nfse_xml(xml, cnpjs_empresa={"11222333000181"})
    assert dados_emit.papel_empresa == "EMITENTE"


def test_parser_ibs_cbs_retencoes_e_cnpj_alfanumerico() -> None:
    xml = _xml_nfse_completo_ibs_cbs(
        chave="35503082212ABC345000199000000000000226040000000001",
        numero="42",
        competencia="2026-04-15",
        emissao="2026-04-16T10:00:00-03:00",
        cnpj_prest="12ABC345000199",
        nome_prest="FORNECEDOR ALFA LTDA",
        cnpj_toma="99888777000281",
        nome_toma="MINHA FILIAL LTDA",
    )
    # Identifica filial pela raiz 99888777
    dados = parsear_nfse_xml(xml, raiz_empresa="99888777")
    assert dados.cnpj_prestador == "12ABC345000199"
    assert dados.papel_empresa == "TOMADORA"
    assert dados.iss_retido is True
    assert dados.valor_servicos == 1000.00
    assert dados.valor_iss == 50.00
    assert dados.valor_retencoes == 115.00
    assert dados.valor_liquido == 885.00
    assert dados.valor_ibs == 10.50
    assert dados.valor_cbs == 8.80

    detalhes = extrair_detalhes_completos_nfse(xml)
    assert detalhes["valores"]["ret_irrf"] == 15.00
    assert detalhes["valores"]["valor_ibs"] == 10.50
    assert detalhes["valores"]["valor_cbs"] == 8.80


def test_parser_evento_cancelamento_e_substituicao() -> None:
    xml_ev = XML_EVENTO_EXEMPLO.read_text(encoding="utf-8")
    ev = parsear_evento_xml(xml_ev)
    assert ev.chave_acesso == "21113002211222333000181000000000000126030000000010"
    assert ev.codigo_evento == "e101101"
    assert ev.tipo_evento == "CANCELAMENTO"
    assert ev.sequencia == 1
    assert "Cancelamento ficticio" in ev.descricao

    xml_subst = """<?xml version="1.0" encoding="utf-8"?>
    <evento versao="1.01" xmlns="http://www.sped.fazenda.gov.br/nfse">
      <infEvento Id="EVT002"><nSeqEvento>002</nSeqEvento>
        <pedRegEvento versao="1.01"><infPedReg>
          <dhEvento>2026-04-20T12:00:00-03:00</dhEvento>
          <chNFSe>CHAVE_ANTIGA_001</chNFSe>
          <e105102>
            <xDesc>Cancelamento por substituicao</xDesc>
            <cMotivo>1</cMotivo>
            <xMotivo>Valor corrigido</xMotivo>
            <chSubstituta>CHAVE_NOVA_002</chSubstituta>
          </e105102>
        </infPedReg></pedRegEvento>
      </infEvento>
    </evento>"""
    ev_s = parsear_evento_xml(xml_subst)
    assert ev_s.tipo_evento == "CANCELAMENTO_POR_SUBSTITUICAO"
    assert ev_s.chave_substituta == "CHAVE_NOVA_002"


def test_api_notas_filtros_totalizadores_e_selecionar_todas(tmp_path: Path) -> None:
    banco = tmp_path / "notas.db"
    executar_migracoes(banco)

    xml_recebida_1 = XML_NFSE_EXEMPLO.read_text(encoding="utf-8")
    xml_evento_1 = XML_EVENTO_EXEMPLO.read_text(encoding="utf-8")
    xml_recebida_2 = _xml_nfse_completo_ibs_cbs(
        chave="35503082211222333000181000000000000226030000000020",
        numero="20",
        competencia="2026-03-10",
        emissao="2026-04-01T08:00:00-03:00",
        cnpj_prest="22333444000155",
        nome_prest="CONSULTORIA BETA LTDA",
        cnpj_toma="99888777000100",
        nome_toma="TOMADOR FICTICIO LTDA",
    )
    xml_emitida = _xml_nfse_completo_ibs_cbs(
        chave="35503082299888777000100000000000000326030000000030",
        numero="30",
        competencia="2026-03-12",
        emissao="2026-03-12T08:00:00-03:00",
        cnpj_prest="99888777000100",
        nome_prest="TOMADOR FICTICIO LTDA",
        cnpj_toma="55666777000188",
        nome_toma="CLIENTE FINAL LTDA",
        v_serv="2000.00",
        v_iss="100.00",
        tp_ret_iss="1",
        v_ret_total="0.00",
        v_liq="2000.00",
    )

    gravar_lote_atomico(
        ambiente="producao_restrita",
        cnpj_consulta="99888777000100",
        documentos=[
            DocumentoPronto(1, None, "NFSE", None, xml_recebida_1, "2026-03-03T12:17:37-03:00"),
            DocumentoPronto(2, None, "EVENTO", "CANCELAMENTO", xml_evento_1, "2026-03-04T10:00:00-03:00"),
            DocumentoPronto(3, None, "NFSE", None, xml_recebida_2, "2026-04-01T08:00:00-03:00"),
            DocumentoPronto(4, None, "NFSE", None, xml_emitida, "2026-03-12T08:00:00-03:00"),
        ],
        novo_ultimo_nsu=4,
        caminho_banco=banco,
    )

    token = "token-fase3"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    # Padrão: somente RECEBIDAS (2 notas: nº 1 cancelada e nº 20 ativa)
    r_padrao = client.get("/api/notas?por_pagina=1", headers=headers)
    assert r_padrao.status_code == 200
    body = r_padrao.json()
    assert len(body["itens"]) == 1  # paginado
    assert body["paginacao"]["total_registros"] == 2
    assert body["paginacao"]["total_paginas"] == 2
    # Totalizadores refletem TODAS as 2 notas do filtro, não só a página 1
    assert body["totalizadores"]["quantidade"] == 2
    assert body["totalizadores"]["valor_servicos"] == 1051.60
    assert body["totalizadores"]["valor_iss"] == 50.00

    # Selecionar todas do filtro retorna os 2 IDs (todas as páginas)
    r_ids = client.get("/api/notas/ids", headers=headers)
    assert r_ids.status_code == 200
    assert r_ids.json()["total"] == 2

    # Filtro por emissão vs competência (nota 20 tem competência 2026-03 e emissão 2026-04)
    r_comp = client.get("/api/notas?mes_ano=2026-03&tipo_data=competencia", headers=headers)
    assert r_comp.json()["totalizadores"]["quantidade"] == 2
    r_emis = client.get("/api/notas?mes_ano=2026-04&tipo_data=emissao", headers=headers)
    assert r_emis.json()["totalizadores"]["quantidade"] == 1
    assert r_emis.json()["itens"][0]["numero"] == "20"

    # Filtro por situação CANCELADA e retenção de ISS
    r_canc = client.get("/api/notas?situacao=CANCELADA", headers=headers)
    assert r_canc.json()["totalizadores"]["quantidade"] == 1
    assert r_canc.json()["itens"][0]["numero"] == "1"

    r_ret = client.get("/api/notas?iss_retido=sim", headers=headers)
    assert r_ret.json()["totalizadores"]["quantidade"] == 1
    assert r_ret.json()["itens"][0]["numero"] == "20"

    # Visão EMITIDAS
    r_emit = client.get("/api/notas?visao=emitidas", headers=headers)
    assert r_emit.json()["totalizadores"]["quantidade"] == 1
    assert r_emit.json()["itens"][0]["numero"] == "30"

    # Detalhes da nota (inclui evento de cancelamento e XML original)
    nota_cancelada_id = r_canc.json()["itens"][0]["id"]
    r_det = client.get(f"/api/notas/{nota_cancelada_id}", headers=headers)
    assert r_det.status_code == 200
    det = r_det.json()
    assert det["nota"]["situacao"] == "CANCELADA"
    assert len(det["eventos"]) == 1
    assert det["eventos"][0]["tipo_evento"] == "CANCELAMENTO"
    assert "<NFSe" in det["xml_original"]

    # Busca unificada (por número, prestador ou chave)
    r_busca = client.get("/api/notas?busca=BETA", headers=headers)
    assert r_busca.status_code == 200
    assert r_busca.json()["totalizadores"]["quantidade"] == 1

    # Resumo anual para a régua de 12 meses
    r_anual = client.get("/api/notas/resumo-anual?ano=2026", headers=headers)
    assert r_anual.status_code == 200
    anual = r_anual.json()
    assert anual["ano"] == 2026
    assert len(anual["meses"]) == 12
    assert anual["meses"][2]["quantidade"] == 2  # Março (índice 2)
    assert anual["meses"][2]["valor_servicos"] == 1051.60

    # Assets locais offline (logo e fonte Archivo)
    assert client.get("/icons/logo.png").status_code == 200
    assert client.get("/static/fonts/archivo.css").status_code == 200
