"""Parser XML para NF-e modelo 55: resNFe, procNFe (com IBS/CBS) e eventos (resEvento/procEventoNFe)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from lxml import etree

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj

NS_NFE = "http://www.portalfiscal.inf.br/nfe"
PARSER_SEGURO = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)

MAPA_CSIT_RESNFE = {
    "1": "AUTORIZADA",
    "2": "DENEGADA",
    "3": "CANCELADA",
}

MAPA_EVENTO_MANIFESTACAO = {
    "210200": "CONFIRMADA",
    "210210": "CIENCIA",
    "210220": "DESCONHECIDA",
    "210240": "NAO_REALIZADA",
}

EVENTOS_CANCELAMENTO_NFE = frozenset({"110111", "110112"})


class ErroParserNFe(Exception):
    """Erro ao interpretar XML de NF-e, resumo ou evento."""


@dataclass
class DadosNFe:
    chave_acesso: str
    numero: str
    serie: str
    data_emissao: str
    cnpj_emitente: str
    nome_emitente: str
    uf_emitente: str
    cnpj_destinatario: str
    nome_destinatario: str
    tp_nf: str
    valor_total: float
    valor_icms: float
    valor_ipi: float
    valor_ibs: float
    valor_cbs: float
    situacao: str
    tem_xml_completo: bool
    protocolo: str = ""

    def para_dict(self) -> dict:
        return asdict(self)


@dataclass
class DadosEventoNFe:
    chave_acesso: str
    tp_evento: str
    sequencia: int
    c_orgao: str
    data_evento: str
    descricao: str
    justificativa: str
    protocolo: str

    def para_dict(self) -> dict:
        return asdict(self)


def _filho(elem: etree._Element | None, *caminho: str) -> etree._Element | None:
    atual = elem
    for tag in caminho:
        if atual is None:
            return None
        encontrado = atual.find(f"{{{NS_NFE}}}{tag}")
        if encontrado is None:
            encontrado = atual.find(tag)
        if encontrado is None:
            for child in atual:
                if isinstance(child.tag, str) and etree.QName(child).localname == tag:
                    encontrado = child
                    break
        atual = encontrado
    return atual


def _texto(elem: etree._Element | None, *caminho: str, padrao: str = "") -> str:
    no = _filho(elem, *caminho) if caminho else elem
    if no is None or no.text is None:
        return padrao
    return no.text.strip()


def _float(elem: etree._Element | None, *caminho: str, padrao: float = 0.0) -> float:
    txt = _texto(elem, *caminho)
    if not txt:
        return padrao
    try:
        return float(txt.replace(",", "."))
    except ValueError:
        return padrao


def _extrair_numero_serie_da_chave(chave: str) -> tuple[str, str]:
    """Extrai série (pos 22..25) e número (pos 25..34) de uma chave de acesso de 44 dígitos."""
    ch = (chave or "").strip()
    if len(ch) != 44:
        return "", ""
    serie = str(int(ch[22:25])) if ch[22:25].isdigit() else ch[22:25]
    numero = str(int(ch[25:34])) if ch[25:34].isdigit() else ch[25:34]
    return numero, serie


def detectar_tipo_xml_nfe(xml_original: str) -> str:
    """Identifica se o XML é COMPLETA (NF-e mod 55), RESUMO, EVENTO ou IGNORAR."""
    if not xml_original or not xml_original.strip():
        return "IGNORAR"
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError:
        return "IGNORAR"

    tag = etree.QName(raiz).localname if isinstance(raiz.tag, str) else ""
    if tag == "resNFe":
        return "RESUMO"
    if tag in ("nfeProc", "NFe"):
        inf = _filho(raiz, "NFe", "infNFe") if tag == "nfeProc" else _filho(raiz, "infNFe")
        modelo = _texto(inf, "ide", "mod")
        if modelo and modelo != "55":
            return "IGNORAR"
        return "COMPLETA"
    if tag in ("resEvento", "procEventoNFe", "evento"):
        return "EVENTO"
    return "IGNORAR"


def parsear_resumo_nfe(xml_original: str) -> DadosNFe:
    """Extrai campos de um XML <resNFe> (NT 2014.002)."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserNFe(f"XML resNFe malformado: {exc}") from exc

    chave = _texto(raiz, "chNFe")
    if not chave:
        raise ErroParserNFe("Elemento <chNFe> ausente no resumo resNFe.")

    numero, serie = _extrair_numero_serie_da_chave(chave)
    cnpj_emit = normalizar_cnpj(_texto(raiz, "CNPJ") or _texto(raiz, "CPF"))
    situacao = MAPA_CSIT_RESNFE.get(_texto(raiz, "cSitNFe"), "AUTORIZADA")

    return DadosNFe(
        chave_acesso=chave,
        numero=numero,
        serie=serie,
        data_emissao=_texto(raiz, "dhEmi"),
        cnpj_emitente=cnpj_emit,
        nome_emitente=_texto(raiz, "xNome"),
        uf_emitente="",
        cnpj_destinatario="",
        nome_destinatario="",
        tp_nf=_texto(raiz, "tpNF"),
        valor_total=_float(raiz, "vNF"),
        valor_icms=0.0,
        valor_ipi=0.0,
        valor_ibs=0.0,
        valor_cbs=0.0,
        situacao=situacao,
        tem_xml_completo=False,
        protocolo=_texto(raiz, "nProt"),
    )


def parsear_nfe_completa(xml_original: str) -> DadosNFe:
    """Extrai campos de uma NF-e completa (<nfeProc> ou <NFe>) incluindo grupos IBS/CBS."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserNFe(f"XML de NF-e malformado: {exc}") from exc

    tag = etree.QName(raiz).localname
    nfe = _filho(raiz, "NFe") if tag == "nfeProc" else raiz
    inf_nfe = _filho(nfe, "infNFe")
    if inf_nfe is None:
        raise ErroParserNFe("Elemento <infNFe> não encontrado no XML da NF-e.")

    inf_prot = _filho(raiz, "protNFe", "infProt") if tag == "nfeProc" else None
    id_attr = (inf_nfe.get("Id") or "").strip()
    chave = _texto(inf_prot, "chNFe") or (id_attr[3:] if id_attr.upper().startswith("NFE") else id_attr)

    ide = _filho(inf_nfe, "ide")
    emit = _filho(inf_nfe, "emit")
    dest = _filho(inf_nfe, "dest")
    icms_tot = _filho(inf_nfe, "total", "ICMSTot")
    ibscbs_tot = _filho(inf_nfe, "total", "IBSCBSTot")

    cstat = _texto(inf_prot, "cStat")
    if cstat in ("101", "151"):
        situacao = "CANCELADA"
    elif cstat in ("110", "301", "302"):
        situacao = "DENEGADA"
    else:
        situacao = "AUTORIZADA"

    return DadosNFe(
        chave_acesso=chave,
        numero=_texto(ide, "nNF"),
        serie=_texto(ide, "serie"),
        data_emissao=_texto(ide, "dhEmi") or _texto(ide, "dEmi"),
        cnpj_emitente=normalizar_cnpj(_texto(emit, "CNPJ") or _texto(emit, "CPF")),
        nome_emitente=_texto(emit, "xNome"),
        uf_emitente=_texto(emit, "enderEmit", "UF"),
        cnpj_destinatario=normalizar_cnpj(
            _texto(dest, "CNPJ") or _texto(dest, "CPF") or _texto(dest, "idEstrangeiro")
        ),
        nome_destinatario=_texto(dest, "xNome"),
        tp_nf=_texto(ide, "tpNF"),
        valor_total=_float(icms_tot, "vNF"),
        valor_icms=_float(icms_tot, "vICMS"),
        valor_ipi=_float(icms_tot, "vIPI"),
        valor_ibs=_float(ibscbs_tot, "gIBS", "vIBS"),
        valor_cbs=_float(ibscbs_tot, "gCBS", "vCBS"),
        situacao=situacao,
        tem_xml_completo=True,
        protocolo=_texto(inf_prot, "nProt"),
    )


def parsear_evento_nfe(xml_original: str) -> DadosEventoNFe:
    """Extrai campos de <resEvento> ou <procEventoNFe>/<evento>."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserNFe(f"XML de evento NF-e malformado: {exc}") from exc

    tag = etree.QName(raiz).localname
    if tag == "resEvento":
        seq_txt = _texto(raiz, "nSeqEvento", "1")
        return DadosEventoNFe(
            chave_acesso=_texto(raiz, "chNFe"),
            tp_evento=_texto(raiz, "tpEvento"),
            sequencia=int(seq_txt) if seq_txt.isdigit() else 1,
            c_orgao=_texto(raiz, "cOrgao"),
            data_evento=_texto(raiz, "dhEvento") or _texto(raiz, "dhRecbto"),
            descricao=_texto(raiz, "xEvento"),
            justificativa="",
            protocolo=_texto(raiz, "nProt"),
        )

    inf_evento = _filho(raiz, "evento", "infEvento") if tag == "procEventoNFe" else _filho(raiz, "infEvento")
    ret_inf = _filho(raiz, "retEvento", "infEvento") if tag == "procEventoNFe" else None
    det_ev = _filho(inf_evento, "detEvento")

    seq_txt = _texto(inf_evento, "nSeqEvento", "1")
    just = _texto(det_ev, "xJust") or _texto(det_ev, "xCorrecao")
    desc = _texto(det_ev, "descEvento") or _texto(ret_inf, "xEvento")

    return DadosEventoNFe(
        chave_acesso=_texto(inf_evento, "chNFe") or _texto(ret_inf, "chNFe"),
        tp_evento=_texto(inf_evento, "tpEvento") or _texto(ret_inf, "tpEvento"),
        sequencia=int(seq_txt) if seq_txt.isdigit() else 1,
        c_orgao=_texto(inf_evento, "cOrgao") or _texto(ret_inf, "cOrgao"),
        data_evento=_texto(inf_evento, "dhEvento") or _texto(ret_inf, "dhRegEvento"),
        descricao=desc,
        justificativa=just,
        protocolo=_texto(ret_inf, "nProt"),
    )


def extrair_detalhes_completos_nfe(xml_original: str) -> dict:
    """Extrai estrutura detalhada da NF-e (completa ou resumo) para visualização na tela."""
    tipo = detectar_tipo_xml_nfe(xml_original)
    if tipo == "RESUMO":
        d = parsear_resumo_nfe(xml_original)
        return {
            "somente_resumo": True,
            "identificacao": {
                "chave_acesso": d.chave_acesso,
                "numero": d.numero,
                "serie": d.serie,
                "data_emissao": d.data_emissao,
                "protocolo": d.protocolo,
                "natureza_operacao": "Resumo da NF-e (registre ciência para obter XML completo)",
            },
            "emitente": {
                "documento": formatar_cnpj(d.cnpj_emitente) if len(d.cnpj_emitente) == 14 else d.cnpj_emitente,
                "nome": d.nome_emitente,
                "uf": "",
            },
            "destinatario": None,
            "totais": {
                "valor_total": d.valor_total,
                "valor_produtos": d.valor_total,
                "valor_icms": 0.0,
                "valor_ipi": 0.0,
                "valor_frete": 0.0,
                "valor_desconto": 0.0,
                "valor_ibs": 0.0,
                "valor_cbs": 0.0,
            },
            "itens": [],
            "informacoes_complementares": "",
        }

    d = parsear_nfe_completa(xml_original)
    raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    tag = etree.QName(raiz).localname
    nfe = _filho(raiz, "NFe") if tag == "nfeProc" else raiz
    inf_nfe = _filho(nfe, "infNFe")
    ide = _filho(inf_nfe, "ide")
    emit = _filho(inf_nfe, "emit")
    dest = _filho(inf_nfe, "dest")
    icms_tot = _filho(inf_nfe, "total", "ICMSTot")

    itens = []
    for det in inf_nfe:
        if isinstance(det.tag, str) and etree.QName(det).localname == "det":
            prod = _filho(det, "prod")
            if prod is not None:
                itens.append(
                    {
                        "item": det.get("nItem") or "",
                        "codigo": _texto(prod, "cProd"),
                        "descricao": _texto(prod, "xProd"),
                        "ncm": _texto(prod, "NCM"),
                        "cfop": _texto(prod, "CFOP"),
                        "unidade": _texto(prod, "uCom"),
                        "quantidade": _float(prod, "qCom"),
                        "valor_unitario": _float(prod, "vUnCom"),
                        "valor_total": _float(prod, "vProd"),
                    }
                )

    return {
        "somente_resumo": False,
        "identificacao": {
            "chave_acesso": d.chave_acesso,
            "numero": d.numero,
            "serie": d.serie,
            "data_emissao": d.data_emissao,
            "protocolo": d.protocolo,
            "natureza_operacao": _texto(ide, "natOp"),
        },
        "emitente": {
            "documento": formatar_cnpj(d.cnpj_emitente) if len(d.cnpj_emitente) == 14 else d.cnpj_emitente,
            "nome": d.nome_emitente,
            "ie": _texto(emit, "IE"),
            "municipio": _texto(emit, "enderEmit", "xMun"),
            "uf": d.uf_emitente,
        },
        "destinatario": {
            "documento": formatar_cnpj(d.cnpj_destinatario)
            if len(d.cnpj_destinatario) == 14
            else d.cnpj_destinatario,
            "nome": d.nome_destinatario,
            "municipio": _texto(dest, "enderDest", "xMun"),
            "uf": _texto(dest, "enderDest", "UF"),
        },
        "totais": {
            "valor_produtos": _float(icms_tot, "vProd"),
            "valor_frete": _float(icms_tot, "vFrete"),
            "valor_desconto": _float(icms_tot, "vDesc"),
            "valor_icms": d.valor_icms,
            "valor_ipi": d.valor_ipi,
            "valor_ibs": d.valor_ibs,
            "valor_cbs": d.valor_cbs,
            "valor_total": d.valor_total,
        },
        "itens": itens,
        "informacoes_complementares": _texto(inf_nfe, "infAdic", "infCpl"),
    }


def _float_opt(elem: etree._Element | None, *caminhos: str) -> float | None:
    txt = _texto(elem, *caminhos)
    if not txt:
        return None
    try:
        return float(txt.replace(",", "."))
    except ValueError:
        return None


def _primeiro_filho_elemento(elem: etree._Element | None) -> etree._Element | None:
    if elem is None:
        return None
    for filho in elem:
        if isinstance(filho.tag, str):
            return filho
    return None


def extrair_dados_danfe(xml_original: str) -> dict:
    """Extrai todos os campos oficiais do XML completo da NF-e para geração do DANFE modelo 55."""
    tipo = detectar_tipo_xml_nfe(xml_original)
    if tipo != "COMPLETA":
        raise ErroParserNFe(
            "A geração de DANFE exige o XML completo da NF-e (nfeProc/NFe). Notas somente com resumo não geram DANFE."
        )

    d = parsear_nfe_completa(xml_original)
    raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    tag = etree.QName(raiz).localname
    nfe = _filho(raiz, "NFe") if tag == "nfeProc" else raiz
    inf_nfe = _filho(nfe, "infNFe")
    inf_supl = _filho(nfe, "infNFeSupl")
    inf_prot = _filho(raiz, "protNFe", "infProt") if tag == "nfeProc" else None

    ide = _filho(inf_nfe, "ide")
    emit = _filho(inf_nfe, "emit")
    ender_emit = _filho(emit, "enderEmit")
    dest = _filho(inf_nfe, "dest")
    ender_dest = _filho(dest, "enderDest")
    total = _filho(inf_nfe, "total")
    icms_tot = _filho(total, "ICMSTot")
    ibscbs_tot = _filho(total, "IBSCBSTot")
    is_tot = _filho(total, "ISTot")
    issqn_tot = _filho(total, "ISSQNtot")
    transp = _filho(inf_nfe, "transp")
    cobr = _filho(inf_nfe, "cobr")
    inf_adic = _filho(inf_nfe, "infAdic")

    # Notas referenciadas
    nf_refs: list[str] = []
    if ide is not None:
        for filho in ide:
            if isinstance(filho.tag, str) and etree.QName(filho).localname == "NFref":
                ref_nfe = _texto(filho, "refNFe")
                if ref_nfe:
                    nf_refs.append(ref_nfe)

    # Fatura e duplicatas
    fat_el = _filho(cobr, "fat")
    fatura = (
        {
            "numero": _texto(fat_el, "nFat"),
            "valor_orig": _float_opt(fat_el, "vOrig"),
            "valor_desc": _float_opt(fat_el, "vDesc"),
            "valor_liq": _float_opt(fat_el, "vLiq"),
        }
        if fat_el is not None
        else None
    )
    duplicatas: list[dict] = []
    if cobr is not None:
        for filho in cobr:
            if isinstance(filho.tag, str) and etree.QName(filho).localname == "dup":
                duplicatas.append(
                    {
                        "numero": _texto(filho, "nDup"),
                        "vencimento": _texto(filho, "dVenc"),
                        "valor": _float(filho, "vDup"),
                    }
                )

    # Transporte e volumes
    transporta = _filho(transp, "transporta")
    veic = _filho(transp, "veicTransp")
    volumes: list[dict] = []
    if transp is not None:
        for filho in transp:
            if isinstance(filho.tag, str) and etree.QName(filho).localname == "vol":
                volumes.append(
                    {
                        "quantidade": _texto(filho, "qVol"),
                        "especie": _texto(filho, "esp"),
                        "marca": _texto(filho, "marca"),
                        "numeracao": _texto(filho, "nVol"),
                        "peso_bruto": _float_opt(filho, "pesoB"),
                        "peso_liquido": _float_opt(filho, "pesoL"),
                    }
                )

    # Itens / Produtos
    itens: list[dict] = []
    for det in inf_nfe:
        if not (isinstance(det.tag, str) and etree.QName(det).localname == "det"):
            continue
        prod = _filho(det, "prod")
        if prod is None:
            continue
        imposto = _filho(det, "imposto")
        icms_grupo = _primeiro_filho_elemento(_filho(imposto, "ICMS"))
        ipi_el = _filho(imposto, "IPI")
        ipi_trib = _filho(ipi_el, "IPITrib")
        ibscbs_el = _filho(imposto, "IBSCBS")
        g_ibscbs = _filho(ibscbs_el, "gIBSCBS")
        g_ibs_uf = _filho(g_ibscbs, "gIBSUF")
        g_ibs_mun = _filho(g_ibscbs, "gIBSMun")
        g_cbs = _filho(g_ibscbs, "gCBS")
        is_el = _filho(imposto, "IS")

        orig = _texto(icms_grupo, "orig")
        cst = _texto(icms_grupo, "CST") or _texto(icms_grupo, "CSOSN")

        # NT 2026.010 item 4.3: se gRed informado, exibe pAliqEfet; senão pIBSUF/pIBSMun/pCBS
        p_ibs_uf = _float_opt(g_ibs_uf, "gRed", "pAliqEfet")
        if p_ibs_uf is None:
            p_ibs_uf = _float_opt(g_ibs_uf, "pIBSUF")
        p_ibs_mun = _float_opt(g_ibs_mun, "gRed", "pAliqEfet")
        if p_ibs_mun is None:
            p_ibs_mun = _float_opt(g_ibs_mun, "pIBSMun")
        p_cbs = _float_opt(g_cbs, "gRed", "pAliqEfet")
        if p_cbs is None:
            p_cbs = _float_opt(g_cbs, "pCBS")

        v_bc_ibscbs = _float_opt(g_ibscbs, "vBC")
        v_ibs_uf = _float_opt(g_ibs_uf, "vIBSUF")
        v_ibs_mun = _float_opt(g_ibs_mun, "vIBSMun")
        v_cbs_item = _float_opt(g_cbs, "vCBS")

        v_bc_is = _float_opt(is_el, "vBCIS")
        p_is = _float_opt(is_el, "pIS")
        v_is_item = _float_opt(is_el, "vIS")

        itens.append(
            {
                "item": det.get("nItem") or "",
                "codigo": _texto(prod, "cProd"),
                "descricao": _texto(prod, "xProd"),
                "ncm": _texto(prod, "NCM"),
                "orig": orig,
                "cst": cst,
                "cfop": _texto(prod, "CFOP"),
                "unidade": _texto(prod, "uCom"),
                "quantidade": _float(prod, "qCom"),
                "valor_unitario": _float(prod, "vUnCom"),
                "valor_total": _float(prod, "vProd"),
                "valor_desc": _float(prod, "vDesc"),
                "p_red_bc": _float_opt(icms_grupo, "pRedBC"),
                "bc_icms": _float(icms_grupo, "vBC"),
                "valor_icms": _float(icms_grupo, "vICMS"),
                "aliq_icms": _float_opt(icms_grupo, "pICMS"),
                "valor_ipi": _float(ipi_trib, "vIPI"),
                "aliq_ipi": _float_opt(ipi_trib, "pIPI"),
                "inf_ad_prod": _texto(det, "infAdProd"),
                "c_class_trib": _texto(ibscbs_el, "cClassTrib"),
                "cst_ibscbs": _texto(ibscbs_el, "CST"),
                "bc_ibscbs": v_bc_ibscbs,
                "p_ibs_uf": p_ibs_uf,
                "v_ibs_uf": v_ibs_uf,
                "p_ibs_mun": p_ibs_mun,
                "v_ibs_mun": v_ibs_mun,
                "p_cbs": p_cbs,
                "v_cbs": v_cbs_item,
                "bc_is": v_bc_is,
                "p_is": p_is,
                "v_is": v_is_item,
                "tem_ibscbs_valores": any(
                    v is not None and v > 0
                    for v in (v_bc_ibscbs, v_ibs_uf, v_ibs_mun, v_cbs_item, v_bc_is, v_is_item)
                ),
            }
        )

    v_nf_tot_xml = _float_opt(total, "vNFTot")
    v_nf_xml = _float(icms_tot, "vNF")

    return {
        "identificacao": {
            "chave_acesso": d.chave_acesso,
            "numero": d.numero,
            "serie": d.serie,
            "tp_nf": _texto(ide, "tpNF") or "1",
            "tp_amb": _texto(ide, "tpAmb") or "1",
            "nat_op": _texto(ide, "natOp"),
            "dh_emi": _texto(ide, "dhEmi") or _texto(ide, "dEmi"),
            "dh_sai_ent": _texto(ide, "dhSaiEnt") or _texto(ide, "dSaiEnt"),
            "protocolo": _texto(inf_prot, "nProt"),
            "dh_recbto": _texto(inf_prot, "dhRecbto"),
            "c_stat_prot": _texto(inf_prot, "cStat"),
            "nf_refs": nf_refs,
        },
        "emitente": {
            "nome": _texto(emit, "xNome"),
            "fantasia": _texto(emit, "xFant"),
            "documento": _texto(emit, "CNPJ") or _texto(emit, "CPF"),
            "ie": _texto(emit, "IE"),
            "iest": _texto(emit, "IEST"),
            "im": _texto(emit, "IM"),
            "crt": _texto(emit, "CRT"),
            "logradouro": _texto(ender_emit, "xLgr"),
            "numero": _texto(ender_emit, "nro"),
            "complemento": _texto(ender_emit, "xCpl"),
            "bairro": _texto(ender_emit, "xBairro"),
            "municipio": _texto(ender_emit, "xMun"),
            "uf": _texto(ender_emit, "UF"),
            "cep": _texto(ender_emit, "CEP"),
            "fone": _texto(ender_emit, "fone"),
        },
        "destinatario": {
            "nome": _texto(dest, "xNome"),
            "documento": _texto(dest, "CNPJ") or _texto(dest, "CPF") or _texto(dest, "idEstrangeiro"),
            "ie": _texto(dest, "IE"),
            "logradouro": _texto(ender_dest, "xLgr"),
            "numero": _texto(ender_dest, "nro"),
            "complemento": _texto(ender_dest, "xCpl"),
            "bairro": _texto(ender_dest, "xBairro"),
            "municipio": _texto(ender_dest, "xMun"),
            "uf": _texto(ender_dest, "UF"),
            "cep": _texto(ender_dest, "CEP"),
            "fone": _texto(ender_dest, "fone"),
        },
        "fatura": fatura,
        "duplicatas": duplicatas,
        "totais": {
            "v_prod": _float(icms_tot, "vProd"),
            "v_frete": _float(icms_tot, "vFrete"),
            "v_seg": _float(icms_tot, "vSeg"),
            "v_desc": _float(icms_tot, "vDesc"),
            "v_outro": _float(icms_tot, "vOutro"),
            "v_nf": v_nf_tot_xml if v_nf_tot_xml is not None else v_nf_xml,
            "v_bc": _float(icms_tot, "vBC"),
            "v_icms": _float(icms_tot, "vICMS"),
            "v_bcst": _float(icms_tot, "vBCST"),
            "v_st": _float(icms_tot, "vST"),
            "v_ipi": _float(icms_tot, "vIPI"),
            "v_ii": _float(icms_tot, "vII"),
            "v_pis": _float(icms_tot, "vPIS"),
            "v_cofins": _float(icms_tot, "vCOFINS"),
            "v_tot_trib": _float(icms_tot, "vTotTrib"),
            "v_fcp": _float(icms_tot, "vFCP"),
            "v_fcpst": _float(icms_tot, "vFCPST"),
            "v_icms_uf_dest": _float(icms_tot, "vICMSUFDest"),
            "v_icms_uf_remet": _float(icms_tot, "vICMSUFRemet"),
            "v_fcp_uf_dest": _float(icms_tot, "vFCPUFDest"),
            "q_bc_mono": _float(icms_tot, "qBCMono"),
            "v_icms_mono": _float(icms_tot, "vICMSMono"),
            "q_bc_mono_reten": _float(icms_tot, "qBCMonoReten"),
            "v_icms_mono_reten": _float(icms_tot, "vICMSMonoReten"),
            "tem_ibscbs_tot": ibscbs_tot is not None or is_tot is not None,
            "v_cbs": _float(ibscbs_tot, "gCBS", "vCBS"),
            "v_ibs_uf": _float(ibscbs_tot, "gIBS", "gIBSUF", "vIBSUF"),
            "v_ibs_mun": _float(ibscbs_tot, "gIBS", "gIBSMun", "vIBSMun"),
            "v_ibs": _float(ibscbs_tot, "gIBS", "vIBS"),
            "v_is": _float(is_tot, "vIS"),
            "v_ibs_mono": _float(ibscbs_tot, "gMono", "vIBSMono"),
            "v_cbs_mono": _float(ibscbs_tot, "gMono", "vCBSMono"),
            "v_ibs_mono_reten": _float(ibscbs_tot, "gMono", "vIBSMonoReten"),
            "v_cbs_mono_reten": _float(ibscbs_tot, "gMono", "vCBSMonoReten"),
            "tem_issqn_tot": issqn_tot is not None,
            "issqn_v_serv": _float(issqn_tot, "vServ"),
            "issqn_v_bc": _float(issqn_tot, "vBC"),
            "issqn_v_iss": _float(issqn_tot, "vISS"),
        },
        "transporte": {
            "mod_frete": _texto(transp, "modFrete"),
            "nome": _texto(transporta, "xNome"),
            "documento": _texto(transporta, "CNPJ") or _texto(transporta, "CPF"),
            "ie": _texto(transporta, "IE"),
            "endereco": _texto(transporta, "xEnder"),
            "municipio": _texto(transporta, "xMun"),
            "uf": _texto(transporta, "UF"),
            "placa": _texto(veic, "placa"),
            "veic_uf": _texto(veic, "UF"),
            "rntc": _texto(veic, "RNTC"),
            "volumes": volumes,
        },
        "itens": itens,
        "adicionais": {
            "inf_cpl": _texto(inf_adic, "infCpl"),
            "inf_ad_fisco": _texto(inf_adic, "infAdFisco"),
            "qr_code": _texto(inf_supl, "qrCode"),
        },
    }
