"""Gerador de DANFSe v2.0 (NT 008/2026) em ReportLab, estritamente a partir do XML da NFS-e."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from lxml import etree
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.config import CREDITO_DESENVOLVEDOR
from telesys_nfse.pdf.qrcode_util import gerar_qrcode_reader, montar_url_consulta_nfse
from telesys_nfse.xml.parser_nfse import PARSER_SEGURO, ErroParserXML, _filho, _float, _texto

MAPA_TP_EMIT = {
    "1": "Prestador",
    "2": "Tomador",
    "3": "Intermediário",
}

MAPA_OP_SIMPLES = {
    "1": "Não Optante",
    "2": "Optante - Microempreendedor Individual (MEI)",
    "3": "Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)",
}

MAPA_REG_AP_SN = {
    "1": "Regime de apuração dos tributos federais e municipal pelo Simples Nacional",
    "2": "Regime de apuração dos tributos federais pelo SN e ISSQN pela NFS-e",
    "3": "Regime de apuração dos tributos federais e municipal pela NFS-e",
}

MAPA_TRIB_ISSQN = {
    "1": "Operação Tributável",
    "2": "Imunidade",
    "3": "Exportação de Serviço",
    "4": "Não Incidência",
}

MAPA_RET_ISSQN = {
    "1": "Não Retido",
    "2": "Retido pelo Tomador",
    "3": "Retido pelo Intermediário",
}

MAPA_SITUACAO_TEXTO = {
    "ATIVA": "NFS-e Gerada",
    "CANCELADA": "NFS-e Cancelada",
    "SUBSTITUIDA": "NFS-e Substituída",
    "BLOQUEADA": "NFS-e Bloqueada por Ofício",
}


def _fmt_moeda(valor: float | None, mostrar_traco_se_none: bool = True) -> str:
    if valor is None:
        return "-" if mostrar_traco_se_none else "R$ 0,00"
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def _fmt_percent(valor: float | None) -> str:
    if valor is None:
        return "-"
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{texto}%"


def _fmt_data(iso: str) -> str:
    if not iso:
        return "-"
    parte = iso.strip()[:10]
    p = parte.split("-")
    if len(p) == 3:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return iso


def _fmt_data_hora(iso: str) -> str:
    if not iso:
        return "-"
    txt = iso.strip()
    data = _fmt_data(txt)
    if "T" in txt and len(txt) >= 19:
        hora = txt[11:19]
        return f"{data} {hora}"
    return data


def _fmt_doc(doc: str) -> str:
    limpo = normalizar_cnpj(doc)
    if len(limpo) == 14:
        return formatar_cnpj(limpo)
    if len(limpo) == 11 and limpo.isdigit():
        return f"{limpo[:3]}.{limpo[3:6]}.{limpo[6:9]}-{limpo[9:11]}"
    return limpo or "-"


def _fmt_cep(cep: str) -> str:
    dig = "".join(c for c in (cep or "") if c.isdigit())
    if len(dig) == 8:
        return f"{dig[:2]}.{dig[2:5]}-{dig[5:8]}"
    return dig or "-"


def _fmt_ibge(cod: str) -> str:
    dig = "".join(c for c in (cod or "") if c.isdigit())
    if len(dig) == 7:
        return f"{dig[:2]}.{dig[2:]}"
    return dig or "-"


def _fmt_fone(fone: str) -> str:
    dig = "".join(c for c in (fone or "") if c.isdigit())
    if len(dig) == 10:
        return f"({dig[:2]}) {dig[2:6]}-{dig[6:]}"
    if len(dig) == 11:
        return f"({dig[:2]}) {dig[2:7]}-{dig[7:]}"
    return fone or "-"


def _fmt_ctribnac(cod: str) -> str:
    dig = "".join(c for c in (cod or "") if c.isdigit())
    if len(dig) == 6:
        return f"{dig[:2]}.{dig[2:4]}.{dig[4:6]}"
    return cod or "-"


def _fmt_nbs(cod: str) -> str:
    dig = "".join(c for c in (cod or "") if c.isdigit())
    if len(dig) == 9:
        return f"{dig[0]}.{dig[1:5]}.{dig[5:7]}.{dig[7:9]}"
    return cod or "-"


def _float_ou_none(elem: etree._Element | None, *caminho: str) -> float | None:
    no = _filho(elem, *caminho)
    if no is None or no.text is None or not no.text.strip():
        return None
    try:
        return float(no.text.strip().replace(",", "."))
    except ValueError:
        return None


def _montar_endereco(end_elem: etree._Element | None) -> str:
    if end_elem is None:
        return "-"
    partes = [
        _texto(end_elem, "xLgr"),
        _texto(end_elem, "nro"),
        _texto(end_elem, "xCpl"),
        _texto(end_elem, "xBairro"),
    ]
    junto = ", ".join(p for p in partes if p)
    return junto or "-"


def extrair_modelo_danfse(
    xml_original: str,
    *,
    situacao: str = "ATIVA",
    eventos: list[dict] | None = None,
) -> dict[str, Any]:
    """Extrai estritamente do XML (e eventos vinculados) todos os campos do DANFSe v2.0."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserXML(f"XML de NFS-e inválido para geração do DANFSe: {exc}") from exc

    inf_nfse = _filho(raiz, "infNFSe")
    if inf_nfse is None:
        raise ErroParserXML("Elemento <infNFSe> ausente no XML.")

    inf_dps = _filho(inf_nfse, "DPS", "infDPS")
    emit = _filho(inf_nfse, "emit")
    prest = _filho(inf_dps, "prest")
    toma = _filho(inf_dps, "toma")
    interm = _filho(inf_dps, "interm")
    valores_nfse = _filho(inf_nfse, "valores")
    valores_dps = _filho(inf_dps, "valores")
    trib_mun = _filho(valores_dps, "trib", "tribMun")
    trib_fed = _filho(valores_dps, "trib", "tribFed")
    tot_trib = _filho(valores_dps, "trib", "totTrib")
    ibscbs_nfse = _filho(inf_nfse, "IBSCBS")
    ibscbs_dps = _filho(inf_dps, "IBSCBS")

    id_attr = (inf_nfse.get("Id") or "").strip()
    chave = id_attr[3:] if id_attr.upper().startswith("NFS") else id_attr

    tp_amb = _texto(inf_dps, "tpAmb") or "1"
    uf_emit = _texto(emit, "enderNac", "UF")
    mun_emi = _texto(inf_nfse, "xLocEmi") or "-"
    mun_prest = _texto(inf_nfse, "xLocPrestacao") or mun_emi
    mun_incid = _texto(inf_nfse, "xLocIncid") or mun_prest

    # Prestador
    doc_prest = _texto(prest, "CNPJ") or _texto(prest, "CPF") or _texto(emit, "CNPJ") or _texto(emit, "CPF")
    end_prest = _filho(emit, "enderNac")
    if end_prest is None:
        end_prest = _filho(prest, "end")
    cep_prest = _texto(emit, "enderNac", "CEP") or _texto(prest, "end", "endNac", "CEP")
    cmun_prest = _texto(emit, "enderNac", "cMun") or _texto(prest, "end", "endNac", "cMun")
    op_sn = _texto(prest, "regTrib", "opSimpNac")
    reg_ap_sn = _texto(prest, "regTrib", "regApTribSN")

    # Tomador
    doc_toma = _texto(toma, "CNPJ") or _texto(toma, "CPF") or _texto(toma, "NIF")
    end_toma = _filho(toma, "end")
    cep_toma = _texto(toma, "end", "endNac", "CEP")
    cmun_toma = _texto(toma, "end", "endNac", "cMun")

    # Intermediário
    doc_interm = _texto(interm, "CNPJ") or _texto(interm, "CPF") or _texto(interm, "NIF")
    nome_interm = _texto(interm, "xNome")

    # Tributação Federal
    v_irrf = _float_ou_none(trib_fed, "vRetIRRF")
    v_cp = _float_ou_none(trib_fed, "vRetCP")
    v_csll = _float_ou_none(trib_fed, "vRetCSLL")
    v_pis = _float_ou_none(trib_fed, "piscofins", "vPis")
    v_cofins = _float_ou_none(trib_fed, "piscofins", "vCofins")

    # IBS/CBS (NT 008 / NT 009)
    v_ibs_tot = _float_ou_none(ibscbs_nfse, "totCIBS", "gIBS", "vIBSTot")
    v_cbs_tot = _float_ou_none(ibscbs_nfse, "totCIBS", "gCBS", "vCBS")
    total_ibs_cbs = (v_ibs_tot or 0.0) + (v_cbs_tot or 0.0)

    v_serv = _float_ou_none(valores_dps, "vServPrest", "vServ")
    v_desc_incond = _float_ou_none(valores_dps, "vDescCondIncond", "vDescIncond")
    v_desc_cond = _float_ou_none(valores_dps, "vDescCondIncond", "vDescCond")
    v_total_ret = _float_ou_none(valores_nfse, "vTotalRet")
    v_liq = _float_ou_none(valores_nfse, "vLiq")
    if v_liq is None and v_serv is not None:
        v_liq = round(max(0.0, v_serv - (v_total_ret or 0.0)), 2)

    v_tot_nf_ibscbs = _float_ou_none(ibscbs_nfse, "totCIBS", "vTotNF")

    # Lei 12.741/2012 (totais aproximados de tributos no XML)
    v_fed = _texto(tot_trib, "vTotTrib", "vTotTribFed") or "-"
    v_est = _texto(tot_trib, "vTotTrib", "vTotTribEst") or "-"
    v_mun = _texto(tot_trib, "vTotTrib", "vTotTribMun") or "-"
    p_sn = _texto(tot_trib, "pTotTribSN")
    linha_trib_aprox = f"Totais aproximados dos Tributos cfe. Lei n° 12.741/2012: Federais: {v_fed}; Estaduais: {v_est}; Municipais: {v_mun};"
    if p_sn:
        linha_trib_aprox += f" Simples Nacional: {p_sn}%."

    x_out_inf = _texto(inf_nfse, "xOutInf")
    obs_partes = []
    if x_out_inf:
        obs_partes.append(x_out_inf)
    obs_partes.append(linha_trib_aprox)

    if eventos:
        for ev in eventos:
            desc_ev = ev.get("descricao") or ev.get("tipo_evento") or ""
            dt_ev = _fmt_data_hora(ev.get("data_evento") or "")
            obs_partes.append(f"Evento registrado ({ev.get('tipo_evento', '')} em {dt_ev}): {desc_ev}")

    sit_norm = (situacao or "ATIVA").upper()

    return {
        "chave_acesso": chave,
        "tipo_ambiente": tp_amb,
        "ambiente_gerador": _texto(inf_nfse, "ambGer") or "-",
        "municipio_cabecalho": f"{mun_emi} - {uf_emit}" if uf_emit else mun_emi,
        "numero_nfse": _texto(inf_nfse, "nNFSe") or "-",
        "competencia": _fmt_data(_texto(inf_dps, "dCompet")),
        "emissao_nfse": _fmt_data_hora(_texto(inf_nfse, "dhProc") or _texto(inf_dps, "dhEmi")),
        "numero_dps": _texto(inf_dps, "nDPS") or "-",
        "serie_dps": _texto(inf_dps, "serie") or "-",
        "emissao_dps": _fmt_data_hora(_texto(inf_dps, "dhEmi")),
        "emitente_label": MAPA_TP_EMIT.get(_texto(inf_dps, "tpEmit"), "Prestador"),
        "situacao_codigo": sit_norm,
        "situacao_label": MAPA_SITUACAO_TEXTO.get(sit_norm, sit_norm),
        "finalidade": "Substituição" if _texto(inf_dps, "subst", "chSubstda") else "-",
        "prestador": {
            "doc": _fmt_doc(doc_prest),
            "im": _texto(prest, "IM") or _texto(emit, "IM") or "-",
            "fone": _fmt_fone(_texto(prest, "fone") or _texto(emit, "fone")),
            "nome": _texto(prest, "xNome") or _texto(emit, "xNome") or "-",
            "mun_uf": f"{mun_emi} / {uf_emit}" if uf_emit else mun_emi,
            "ibge_cep": f"{_fmt_ibge(cmun_prest)} / {_fmt_cep(cep_prest)}",
            "endereco": _montar_endereco(end_prest),
            "email": _texto(prest, "email") or _texto(emit, "email") or "-",
            "simples": MAPA_OP_SIMPLES.get(op_sn, "-"),
            "reg_ap_sn": MAPA_REG_AP_SN.get(reg_ap_sn, "-"),
        },
        "tomador": {
            "identificado": bool(doc_toma or _texto(toma, "xNome")),
            "doc": _fmt_doc(doc_toma),
            "im": _texto(toma, "IM") or "-",
            "fone": _fmt_fone(_texto(toma, "fone")),
            "nome": _texto(toma, "xNome") or "-",
            "mun_uf": f"{mun_emi} / {uf_emit}" if (cmun_toma == cmun_prest and uf_emit) else "-",
            "ibge_cep": f"{_fmt_ibge(cmun_toma)} / {_fmt_cep(cep_toma)}",
            "endereco": _montar_endereco(end_toma),
            "email": _texto(toma, "email") or "-",
        },
        "intermediario": {
            "identificado": bool(doc_interm or nome_interm),
            "doc": _fmt_doc(doc_interm),
            "nome": nome_interm or "-",
        },
        "servico": {
            "cod_trib": f"{_fmt_ctribnac(_texto(inf_dps, 'serv', 'cServ', 'cTribNac'))} / {_texto(inf_dps, 'serv', 'cServ', 'cTribMun') or '-'}",
            "cod_nbs": _fmt_nbs(_texto(inf_dps, "serv", "cServ", "cNBS")),
            "local": f"{mun_prest} / {uf_emit or '-'} / -",
            "x_trib_nac": _texto(inf_nfse, "xTribNac") or "-",
            "descricao": _texto(inf_dps, "serv", "cServ", "xDescServ") or "-",
        },
        "issqn": {
            "tipo": MAPA_TRIB_ISSQN.get(_texto(trib_mun, "tribISSQN"), "-"),
            "local_incid": f"{mun_incid} / {uf_emit or '-'} / -",
            "bc": _fmt_moeda(_float_ou_none(valores_nfse, "vBC")),
            "aliquota": _fmt_percent(
                _float_ou_none(valores_nfse, "pAliqAplic")
                or _float_ou_none(trib_mun, "pAliq")
            ),
            "retencao": MAPA_RET_ISSQN.get(_texto(trib_mun, "tpRetISSQN"), "-"),
            "apurado": _fmt_moeda(_float_ou_none(valores_nfse, "vISSQN")),
        },
        "federal": {
            "irrf": _fmt_moeda(v_irrf),
            "cp": _fmt_moeda(v_cp),
            "csll": _fmt_moeda(v_csll),
            "pis": _fmt_moeda(v_pis),
            "cofins": _fmt_moeda(v_cofins),
            "desc_cs": "-",
        },
        "ibscbs": {
            "cst_cclasstrib": f"{_texto(ibscbs_dps, 'valores', 'trib', 'gIBSCBS', 'CST') or '-'} / {_texto(ibscbs_dps, 'valores', 'trib', 'gIBSCBS', 'cClassTrib') or '-'}",
            "indop_local": f"{_texto(ibscbs_dps, 'cIndOp') or '-'} / {_texto(ibscbs_nfse, 'cLocalidadeIncid') or '-'} / {_texto(ibscbs_nfse, 'xLocalidadeIncid') or '-'} / -",
            "exclusoes": _fmt_moeda(_float_ou_none(ibscbs_nfse, "valores", "vCalcReeRepRes"), mostrar_traco_se_none=False),
            "bc": _fmt_moeda(_float_ou_none(ibscbs_nfse, "valores", "vBC")),
            "red_aliq": "- / - / -",
            "aliq_uf_mun": f"{_fmt_percent(_float_ou_none(ibscbs_nfse, 'valores', 'uf', 'pIBSUF'))} / {_fmt_percent(_float_ou_none(ibscbs_nfse, 'valores', 'mun', 'pIBSMun'))}",
            "aliq_efet_mun": _fmt_percent(_float_ou_none(ibscbs_nfse, "valores", "mun", "pAliqEfetMun")),
            "val_mun": _fmt_moeda(_float_ou_none(ibscbs_nfse, "totCIBS", "gIBS", "gIBSMunTot", "vIBSMun")),
            "aliq_efet_uf": _fmt_percent(_float_ou_none(ibscbs_nfse, "valores", "uf", "pAliqEfetUF")),
            "val_uf": _fmt_moeda(_float_ou_none(ibscbs_nfse, "totCIBS", "gIBS", "gIBSUFTot", "vIBSUF")),
            "val_ibs_tot": _fmt_moeda(v_ibs_tot),
            "aliq_cbs": _fmt_percent(_float_ou_none(ibscbs_nfse, "valores", "fed", "pCBS")),
            "aliq_efet_cbs": _fmt_percent(_float_ou_none(ibscbs_nfse, "valores", "fed", "pAliqEfetFed")),
            "val_cbs_tot": _fmt_moeda(v_cbs_tot),
        },
        "totais": {
            "v_serv": _fmt_moeda(v_serv),
            "desc_incond": _fmt_moeda(v_desc_incond),
            "desc_cond": _fmt_moeda(v_desc_cond),
            "total_ret": _fmt_moeda(v_total_ret),
            "v_liq": _fmt_moeda(v_liq),
            "total_ibscbs": _fmt_moeda(total_ibs_cbs, mostrar_traco_se_none=False),
            "v_liq_ibscbs": _fmt_moeda(v_tot_nf_ibscbs if v_tot_nf_ibscbs is not None else 0.0, mostrar_traco_se_none=False),
        },
        "observacoes": "\n".join(obs_partes),
    }


def _quebrar_linhas(canvas: Canvas, texto: str, fonte: str, tamanho: float, largura_max: float) -> list[str]:
    linhas_finais: list[str] = []
    for paragrafo in (texto or "-").split("\n"):
        palavras = paragrafo.split(" ")
        atual = ""
        for p in palavras:
            candidato = f"{atual} {p}".strip() if atual else p
            if canvas.stringWidth(candidato, fonte, tamanho) <= largura_max:
                atual = candidato
            else:
                if atual:
                    linhas_finais.append(atual)
                atual = p
        if atual:
            linhas_finais.append(atual)
    return linhas_finais or ["-"]


def _campo(
    c: Canvas,
    x: float,
    y_topo: float,
    rotulo: str,
    valor: str,
    largura: float,
    *,
    negrito_valor: bool = False,
    tam_valor: float = 7.2,
) -> None:
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 6.2)
    c.drawString(x, y_topo - 7, rotulo)

    fonte_v = "Helvetica-Bold" if negrito_valor else "Helvetica"
    c.setFont(fonte_v, tam_valor)
    txt = str(valor or "-")
    # Trunca suavemente se ultrapassar a largura da célula
    while len(txt) > 3 and c.stringWidth(txt, fonte_v, tam_valor) > largura - 4:
        txt = txt[:-4] + "..."
    c.drawString(x, y_topo - 15.5, txt)


def _linha_h(c: Canvas, x1: float, x2: float, y: float, espessura: float = 0.6) -> None:
    c.setStrokeColor(colors.black)
    c.setLineWidth(espessura)
    c.line(x1, y, x2, y)


def desenhar_pagina_danfse(c: Canvas, dados: dict[str, Any]) -> None:
    """Desenha uma página A4 retrato fiel ao leiaute DANFSe v2.0 (NT 008/2026)."""
    largura_pag, altura_pag = A4
    margem = 8.5 * mm
    x0 = margem
    x1 = largura_pag - margem
    w = x1 - x0
    y_topo = altura_pag - margem
    y_base = margem + 4 * mm  # Espaço discreto abaixo da borda para crédito do desenvolvedor

    # Borda externa do DANFSe
    c.setStrokeColor(colors.black)
    c.setLineWidth(0.9)
    c.rect(x0, y_base, w, y_topo - y_base, stroke=1, fill=0)

    y = y_topo
    pad = 4.5

    # ================= CABEÇALHO =================
    h_cab = 34
    # Logo estilizada NFSe à esquerda
    c.setFont("Helvetica-Bold", 20)
    c.setFillColor(colors.HexColor("#1b8a5a"))
    c.drawString(x0 + pad, y - 22, "NF")
    c.setFillColor(colors.HexColor("#1d4ed8"))
    c.drawString(x0 + pad + 28, y - 22, "Se")
    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica", 6.5)
    c.drawString(x0 + pad + 56, y - 14, "Nota Fiscal de")
    c.drawString(x0 + pad + 56, y - 22, "Serviço eletrônica")

    # Centro: Título DANFSe v2.0
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawCentredString(x0 + w / 2, y - 14, "DANFSe v2.0")
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(x0 + w / 2, y - 25, "Documento Auxiliar da NFS-e")

    # Direita: Município e Ambiente
    x_dir_cab = x1 - 135
    c.setFont("Helvetica", 7.2)
    c.drawString(x_dir_cab, y - 11, f"Município: {dados['municipio_cabecalho']}")
    c.setFont("Helvetica", 6.3)
    c.drawString(x_dir_cab, y - 20, f"Ambiente Gerador: {dados['ambiente_gerador']}")
    c.drawString(x_dir_cab, y - 28, f"Tipo de Ambiente: {dados['tipo_ambiente']}")

    y -= h_cab
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 1: CHAVE, IDENTIFICAÇÃO E QR CODE =================
    h_b1 = 86
    w_qr_col = 135
    x_qr_col = x1 - w_qr_col
    w_esq = w - w_qr_col

    # Chave de acesso
    _campo(c, x0 + pad, y - 2, "CHAVE DE ACESSO DA NFS-e", dados["chave_acesso"], w_esq - pad, negrito_valor=True, tam_valor=7.5)

    # Linha 1 (3 colunas)
    col3 = w_esq / 3
    y_r1 = y - 22
    _campo(c, x0 + pad, y_r1, "NÚMERO DA NFS-e", dados["numero_nfse"], col3 - pad, negrito_valor=True)
    _campo(c, x0 + col3, y_r1, "COMPETÊNCIA DA NFS-e", dados["competencia"], col3 - pad)
    _campo(c, x0 + 2 * col3, y_r1, "DATA E HORA DA EMISSÃO DA NFS-e", dados["emissao_nfse"], col3 - pad)

    # Linha 2 (3 colunas)
    y_r2 = y - 43
    _campo(c, x0 + pad, y_r2, "NÚMERO DA DPS", dados["numero_dps"], col3 - pad)
    _campo(c, x0 + col3, y_r2, "SÉRIE DA DPS", dados["serie_dps"], col3 - pad)
    _campo(c, x0 + 2 * col3, y_r2, "DATA E HORA DA EMISSÃO DA DPS", dados["emissao_dps"], col3 - pad)

    # Linha 3 (3 colunas)
    y_r3 = y - 64
    _campo(c, x0 + pad, y_r3, "EMITENTE DA NFS-e", dados["emitente_label"], col3 - pad)
    _campo(c, x0 + col3, y_r3, "SITUAÇÃO DA NFS-e", dados["situacao_label"], col3 - pad, negrito_valor=dados["situacao_codigo"] != "ATIVA")
    _campo(c, x0 + 2 * col3, y_r3, "FINALIDADE", dados["finalidade"], col3 - pad)

    # QR Code à direita
    url_qr = montar_url_consulta_nfse(dados["chave_acesso"], dados["tipo_ambiente"])
    qr_reader = gerar_qrcode_reader(url_qr)
    qr_size = 46
    c.drawImage(qr_reader, x_qr_col + (w_qr_col - qr_size) / 2, y - qr_size - 4, width=qr_size, height=qr_size)
    c.setFont("Helvetica", 5.5)
    c.setFillColor(colors.black)
    legenda = [
        "A autenticidade desta NFS-e pode ser verificada",
        "pela leitura deste código QR ou pela consulta da",
        "chave de acesso no portal nacional da NFS-e",
    ]
    y_leg = y - qr_size - 12
    for linha in legenda:
        c.drawCentredString(x_qr_col + w_qr_col / 2, y_leg, linha)
        y_leg -= 6.8

    y -= h_b1
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 2: PRESTADOR / FORNECEDOR =================
    p = dados["prestador"]
    h_b2 = 82
    col4 = w / 4
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "PRESTADOR / FORNECEDOR")
    _campo(c, x0 + col4, y - 1, "CNPJ / CPF / NIF", p["doc"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 1, "Indicador Municipal (Inscrição)", p["im"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 1, "Telefone", p["fone"], col4 - pad)

    _campo(c, x0 + pad, y - 21, "Nome / Nome Empresarial", p["nome"], 2 * col4 - pad, negrito_valor=False, tam_valor=6.9)
    _campo(c, x0 + 2 * col4, y - 21, "Município / Sigla UF", p["mun_uf"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 21, "Código IBGE / CEP", p["ibge_cep"], col4 - pad)

    _campo(c, x0 + pad, y - 41, "Endereço", p["endereco"], 2 * col4 - pad)
    _campo(c, x0 + 2 * col4, y - 41, "E-mail", p["email"], 2 * col4 - pad)

    _campo(c, x0 + pad, y - 61, "Simples Nacional na Data de Competência", p["simples"], 2 * col4 - pad)
    _campo(c, x0 + 2 * col4, y - 61, "Regime de Apuração Tributária pelo SN", p["reg_ap_sn"], 2 * col4 - pad)

    y -= h_b2
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 3: TOMADOR / ADQUIRENTE =================
    t = dados["tomador"]
    h_b3 = 62
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "TOMADOR / ADQUIRENTE")
    _campo(c, x0 + col4, y - 1, "CNPJ / CPF / NIF", t["doc"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 1, "Indicador Municipal (Inscrição)", t["im"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 1, "Telefone", t["fone"], col4 - pad)

    _campo(c, x0 + pad, y - 21, "Nome / Nome Empresarial", t["nome"], 2 * col4 - pad, negrito_valor=False, tam_valor=6.9)
    _campo(c, x0 + 2 * col4, y - 21, "Município / Sigla UF", t["mun_uf"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 21, "Código IBGE / CEP", t["ibge_cep"], col4 - pad)

    _campo(c, x0 + pad, y - 41, "Endereço", t["endereco"], 2 * col4 - pad)
    _campo(c, x0 + 2 * col4, y - 41, "E-mail", t["email"], 2 * col4 - pad)

    y -= h_b3
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 4: DESTINATÁRIO E INTERMEDIÁRIO =================
    c.setFont("Helvetica", 6.8)
    c.drawCentredString(x0 + w / 2, y - 9.5, "DESTINATÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    y -= 13
    _linha_h(c, x0, x1, y, 0.4)

    interm = dados["intermediario"]
    if interm["identificado"]:
        c.setFont("Helvetica-Bold", 6.8)
        c.drawString(x0 + pad, y - 9.5, f"INTERMEDIÁRIO: {interm['nome']} — CNPJ/CPF: {interm['doc']}")
    else:
        c.setFont("Helvetica", 6.8)
        c.drawCentredString(x0 + w / 2, y - 9.5, "INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    y -= 13
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 5: SERVIÇO PRESTADO =================
    s = dados["servico"]
    h_b5 = 62
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "SERVIÇO PRESTADO")
    _campo(c, x0 + col4, y - 1, "Código de Tributação Nacional/Municipal", s["cod_trib"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 1, "Código da NBS", s["cod_nbs"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 1, "Local da Prestação / Sigla UF / País", s["local"], col4 - pad)

    c.setFont("Helvetica", 6.8)
    linhas_trib = _quebrar_linhas(c, s["x_trib_nac"], "Helvetica", 6.8, w - 2 * pad)[:2]
    y_st = y - 26
    for ln in linhas_trib:
        c.drawString(x0 + pad, y_st, ln)
        y_st -= 8

    c.setFont("Helvetica-Bold", 6.2)
    c.drawString(x0 + pad, y - 42, "Descrição do Serviço")
    c.setFont("Helvetica", 7.0)
    linhas_desc = _quebrar_linhas(c, s["descricao"], "Helvetica", 7.0, w - 2 * pad)[:2]
    y_sd = y - 50
    for ln in linhas_desc:
        c.drawString(x0 + pad, y_sd, ln)
        y_sd -= 8.2

    y -= h_b5
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 6: TRIBUTAÇÃO MUNICIPAL (ISSQN) =================
    iss = dados["issqn"]
    h_b6 = 42
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "TRIBUTAÇÃO MUNICIPAL (ISSQN)")
    _campo(c, x0 + col4, y - 1, "Tipo de Tributação do ISSQN", iss["tipo"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 1, "Município / Sigla UF / País de Incidência do ISSQN", iss["local_incid"], 2 * col4 - pad)

    _campo(c, x0 + pad, y - 21, "BC ISSQN", iss["bc"], col4 - pad)
    _campo(c, x0 + col4, y - 21, "Alíquota Aplicada", iss["aliquota"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 21, "Retenção do ISSQN", iss["retencao"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 21, "ISSQN Apurado", iss["apurado"], col4 - pad)

    y -= h_b6
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 7: TRIBUTAÇÃO FEDERAL (EXCETO CBS) =================
    fed = dados["federal"]
    h_b7 = 42
    c.setFont("Helvetica-Bold", 6.5)
    c.drawString(x0 + pad, y - 10, "TRIBUTAÇÃO FEDERAL (EXCETO CBS)")
    _campo(c, x0 + col4 + 6, y - 1, "IRRF", fed["irrf"], col4 - pad - 6)
    _campo(c, x0 + 2 * col4, y - 1, "Contribuição Previdenciária - Retida", fed["cp"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 1, "Contribuições Sociais - Retidas", fed["csll"], col4 - pad)

    _campo(c, x0 + pad, y - 21, "PIS - Débito Apuração Própria", fed["pis"], col4 - pad)
    _campo(c, x0 + col4, y - 21, "COFINS - Débito Apuração Própria", fed["cofins"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 21, "Descrição Contrib. Sociais - Retidas", fed["desc_cs"], 2 * col4 - pad)

    y -= h_b7
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 8: TRIBUTAÇÃO IBS/CBS =================
    ic = dados["ibscbs"]
    h_b8 = 84
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "TRIBUTAÇÃO IBS/CBS")
    _campo(c, x0 + col4, y - 1, "CST / cClassTrib", ic["cst_cclasstrib"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 1, "Indicador de Operação / IBGE / Município / UF", ic["indop_local"], 2 * col4 - pad)

    _campo(c, x0 + pad, y - 21, "Exclusões e Reduções da Base de Cálculo", ic["exclusoes"], col4 - pad)
    _campo(c, x0 + col4, y - 21, "Base de Cálculo Após Exclusões e Reduções", ic["bc"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 21, "Red. Alíquota IBS / Red. Alíquota CBS", ic["red_aliq"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 21, "Alíquota - IBS UF / IBS Mun", ic["aliq_uf_mun"], col4 - pad)

    _campo(c, x0 + pad, y - 42, "Alíq. Efetiva Municipal - IBS", ic["aliq_efet_mun"], col4 - pad)
    _campo(c, x0 + col4, y - 42, "Valor Apurado Municipal - IBS", ic["val_mun"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 42, "Alíq. Efetiva Estadual - IBS", ic["aliq_efet_uf"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 42, "Valor Apurado Estadual - IBS", ic["val_uf"], col4 - pad)

    _campo(c, x0 + pad, y - 63, "Valor Total Apurado - IBS", ic["val_ibs_tot"], col4 - pad)
    _campo(c, x0 + col4, y - 63, "Alíquota - CBS", ic["aliq_cbs"], col4 - pad)
    _campo(c, x0 + 2 * col4, y - 63, "Alíquota Efetiva - CBS", ic["aliq_efet_cbs"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 63, "Valor Total Apurado - CBS", ic["val_cbs_tot"], col4 - pad)

    y -= h_b8
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 9: VALOR TOTAL DA NFS-e =================
    tot = dados["totais"]
    h_b9 = 44
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "VALOR TOTAL DA NFS-e")
    _campo(c, x0 + col4, y - 1, "VALOR DA OPERAÇÃO / SERVIÇO", tot["v_serv"], col4 - pad, negrito_valor=True)
    _campo(c, x0 + 2 * col4, y - 1, "Desconto Incondicionado", tot["desc_incond"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 1, "Desconto Condicionado", tot["desc_cond"], col4 - pad)

    _campo(c, x0 + pad, y - 22, "Total das Retenções (ISSQN / Federais)", tot["total_ret"], col4 - pad)
    _campo(c, x0 + col4, y - 22, "VALOR LÍQUIDO DA NFS-e", tot["v_liq"], col4 - pad, negrito_valor=True)
    _campo(c, x0 + 2 * col4, y - 22, "Total do IBS/CBS", tot["total_ibscbs"], col4 - pad)
    _campo(c, x0 + 3 * col4, y - 22, "VALOR LÍQUIDO DA NFS-e + IBS/CBS", tot["v_liq_ibscbs"], col4 - pad)

    y -= h_b9
    _linha_h(c, x0, x1, y)

    # ================= BLOCO 10: INFORMAÇÕES COMPLEMENTARES =================
    h_canhoto = 26
    y_canhoto = y_base + h_canhoto

    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(x0 + pad, y - 10, "INFORMAÇÕES COMPLEMENTARES")
    c.setFont("Helvetica", 6.8)
    linhas_obs = _quebrar_linhas(c, dados["observacoes"], "Helvetica", 6.8, w - 2 * pad)
    y_obs = y - 22
    for ln in linhas_obs:
        if y_obs < y_canhoto + 8:
            break
        c.drawString(x0 + pad, y_obs, ln)
        y_obs -= 8.5

    # ================= CANHOTO INFERIOR =================
    _linha_h(c, x0, x1, y_canhoto, 0.8)
    x_c2 = x0 + w * 0.25
    x_c3 = x0 + w * 0.50
    c.setLineWidth(0.6)
    c.line(x_c2, y_base, x_c2, y_canhoto)
    c.line(x_c3, y_base, x_c3, y_canhoto)

    c.setFont("Helvetica-Bold", 6.2)
    c.drawString(x0 + pad, y_canhoto - 9, "DATA CIENTIFICAÇÃO:")
    c.drawString(x_c2 + pad, y_canhoto - 9, "IDENTIFICAÇÃO E ASSINATURA")
    c.drawString(x_c3 + pad, y_canhoto - 9, "Nº NFS-e / CHAVE NFS-e")
    c.setFont("Helvetica", 6.8)
    c.drawString(x_c3 + pad, y_canhoto - 19, f"{dados['numero_nfse']} / {dados['chave_acesso']}")

    # ================= MARCA D'ÁGUA (CANCELADA / SUBSTITUÍDA) =================
    if dados["situacao_codigo"] in ("CANCELADA", "SUBSTITUIDA", "BLOQUEADA"):
        c.saveState()
        c.translate(largura_pag / 2, altura_pag / 2)
        c.rotate(38)
        c.setFillColor(colors.Color(0.85, 0.12, 0.12, alpha=0.22))
        c.setFont("Helvetica-Bold", 58)
        texto_marca = "SUBSTITUÍDA" if dados["situacao_codigo"] == "SUBSTITUIDA" else dados["situacao_codigo"]
        c.drawCentredString(0, 0, texto_marca)
        c.restoreState()

    # ================= CRÉDITO DISCRETO NO RODAPÉ =================
    c.setFillColor(colors.HexColor("#94a3b8"))
    c.setFont("Helvetica", 5.8)
    c.drawRightString(x1, y_base - 8, f"Telesys NFSe • Desenvolvido por {CREDITO_DESENVOLVEDOR}")


def gerar_danfse_pdf_bytes(
    xml_original: str,
    *,
    situacao: str = "ATIVA",
    eventos: list[dict] | None = None,
) -> bytes:
    """Gera o PDF de um DANFSe individual em memória e retorna os bytes."""
    dados = extrair_modelo_danfse(xml_original, situacao=situacao, eventos=eventos)
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=A4)
    c.setTitle(f"DANFSe {dados['numero_nfse']} - {dados['chave_acesso']}")
    c.setAuthor(CREDITO_DESENVOLVEDOR)
    c.setCreator("Telesys NFSe")
    desenhar_pagina_danfse(c, dados)
    c.showPage()
    c.save()
    return buffer.getvalue()
