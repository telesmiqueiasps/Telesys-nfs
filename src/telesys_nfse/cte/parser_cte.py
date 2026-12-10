"""Parser XML para CT-e (modelo 57; guarda 67/64 com aviso) e eventos (procEventoCTe)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from lxml import etree

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj

NS_CTE = "http://www.portalfiscal.inf.br/cte"
PARSER_SEGURO = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)

CHAVE_SIGILO_TERCEIRO = "9" * 44

MAPA_TP_CTE = {
    "0": "Normal",
    "1": "Complemento",
    "2": "Anulação",
    "3": "Substituição",
}

MAPA_MODAL_CTE = {
    "01": "Rodoviário",
    "02": "Aéreo",
    "03": "Aquaviário",
    "04": "Ferroviário",
    "05": "Dutoviário",
    "06": "Multimodal",
}

MAPA_TOMA3 = {
    "0": "REMETENTE",
    "1": "EXPEDIDOR",
    "2": "RECEBEDOR",
    "3": "DESTINATARIO",
}

EVENTOS_CANCELAMENTO_CTE = frozenset({"110111"})


class ErroParserCTe(Exception):
    """Erro ao interpretar XML de CT-e ou evento de CT-e."""


@dataclass
class DadosCTe:
    chave_acesso: str
    modelo: str
    numero: str
    serie: str
    tp_cte: str
    modal: str
    data_emissao: str
    cnpj_emitente: str
    nome_emitente: str
    uf_emitente: str
    cnpj_remetente: str
    nome_remetente: str
    cnpj_destinatario: str
    nome_destinatario: str
    cnpj_tomador: str
    nome_tomador: str
    papel_empresa: str
    uf_inicio: str
    mun_inicio: str
    uf_fim: str
    mun_fim: str
    valor_prestacao: float
    valor_receber: float
    valor_icms: float
    valor_ibs: float
    valor_cbs: float
    situacao: str = "AUTORIZADA"
    chaves_nfe: list[str] = field(default_factory=list)
    chaves_nfe_ocultas: bool = False
    protocolo: str = ""

    def para_dict(self) -> dict:
        return asdict(self)


@dataclass
class DadosEventoCTe:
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


def _filho(elem: etree._Element | None, *caminhos: str) -> etree._Element | None:
    atual = elem
    for nome in caminhos:
        if atual is None:
            return None
        encontrado = None
        for ch in atual:
            if isinstance(ch.tag, str) and etree.QName(ch).localname == nome:
                encontrado = ch
                break
        atual = encontrado
    return atual


def _texto(elem: etree._Element | None, *caminhos: str, padrao: str = "") -> str:
    alvo = _filho(elem, *caminhos) if caminhos else elem
    if alvo is None or alvo.text is None:
        return padrao
    return alvo.text.strip()


def _float(elem: etree._Element | None, *caminhos: str, padrao: float = 0.0) -> float:
    txt = _texto(elem, *caminhos)
    if not txt:
        return padrao
    try:
        return float(txt.replace(",", "."))
    except ValueError:
        return padrao


def _primeiro_filho_elemento(elem: etree._Element | None) -> etree._Element | None:
    if elem is None:
        return None
    for ch in elem:
        if isinstance(ch.tag, str):
            return ch
    return None


def _doc_ator(elem: etree._Element | None) -> str:
    if elem is None:
        return ""
    return normalizar_cnpj(_texto(elem, "CNPJ") or _texto(elem, "CPF"))


def detectar_tipo_xml_cte(xml_original: str) -> str:
    """Identifica se o XML é um CT-e/CT-e OS/GTV-e ('CTE'), evento ('EVENTO') ou 'OUTRO'."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except Exception:
        return "OUTRO"
    tag = etree.QName(raiz).localname
    if tag in ("cteProc", "CTe", "cteOSProc", "CTeOS", "gtveProc", "GTVe", "cteSimpProc", "CTeSimp"):
        return "CTE"
    if tag in ("procEventoCTe", "eventoCTe"):
        return "EVENTO"
    return "OUTRO"


def _identificar_papel_empresa(
    *,
    cnpjs_empresa: set[str],
    raizes_empresa: set[str],
    cnpj_tomador: str,
    cnpj_dest: str,
    cnpj_rem: str,
    cnpj_exped: str,
    cnpj_receb: str,
    cnpj_emit: str,
    cnpjs_aut_xml: set[str],
) -> str:
    def _bate(doc: str) -> bool:
        if not doc:
            return False
        if doc in cnpjs_empresa:
            return True
        return len(doc) == 14 and doc[:8] in raizes_empresa

    if not cnpjs_empresa and not raizes_empresa:
        return "OUTRO"

    # Prioridade semântica de papéis recebidos
    if _bate(cnpj_tomador):
        return "TOMADOR"
    if _bate(cnpj_dest):
        return "DESTINATARIO"
    if _bate(cnpj_rem):
        return "REMETENTE"
    if _bate(cnpj_exped):
        return "EXPEDIDOR"
    if _bate(cnpj_receb):
        return "RECEBEDOR"
    if any(_bate(c) for c in cnpjs_aut_xml):
        return "TERCEIRO"
    if _bate(cnpj_emit):
        return "EMITENTE"
    return "OUTRO"


def parsear_cte(
    xml_original: str,
    cnpjs_empresa: list[str] | set[str] | None = None,
) -> DadosCTe:
    """Interpreta procCTe / CTe (e preserva modelos 67/64) extraindo campos, IBS/CBS, papel e chaves NF-e."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserCTe(f"XML CT-e malformado: {exc}") from exc

    tag = etree.QName(raiz).localname
    if tag == "cteProc":
        cte_el = _filho(raiz, "CTe")
        inf_prot = _filho(raiz, "protCTe", "infProt")
    elif tag == "cteOSProc":
        cte_el = _filho(raiz, "CTeOS")
        inf_prot = _filho(raiz, "protCTe", "infProt")
    elif tag == "gtveProc":
        cte_el = _filho(raiz, "GTVe")
        inf_prot = _filho(raiz, "protCTe", "infProt")
    elif tag == "cteSimpProc":
        cte_el = _filho(raiz, "CTeSimp")
        inf_prot = _filho(raiz, "protCTe", "infProt")
    else:
        cte_el = raiz
        inf_prot = None

    inf_cte = _filho(cte_el, "infCte")
    if inf_cte is None:
        raise ErroParserCTe("Elemento <infCte> não encontrado no XML.")

    ide = _filho(inf_cte, "ide")
    emit = _filho(inf_cte, "emit")
    rem = _filho(inf_cte, "rem")
    dest = _filho(inf_cte, "dest")
    exped = _filho(inf_cte, "exped")
    receb = _filho(inf_cte, "receb")
    v_prest = _filho(inf_cte, "vPrest")
    imp = _filho(inf_cte, "imp")
    icms_grupo = _primeiro_filho_elemento(_filho(imp, "ICMS"))
    ibscbs = _filho(imp, "IBSCBS")
    g_ibscbs = _filho(ibscbs, "gIBSCBS")

    id_attr = (inf_cte.get("Id") or "").strip()
    chave = id_attr
    for pref in ("CTeOS", "CTe", "GTVe"):
        if chave.startswith(pref):
            chave = chave[len(pref) :]
            break
    if not chave:
        chave = _texto(inf_prot, "chCTe")

    modelo = _texto(ide, "mod") or "57"
    numero = _texto(ide, "nCT")
    serie = _texto(ide, "serie")
    tp_cte = _texto(ide, "tpCTe") or "0"
    modal = _texto(ide, "modal") or "01"
    data_emissao = _texto(ide, "dhEmi")

    cnpj_emit = _doc_ator(emit)
    nome_emit = _texto(emit, "xNome")
    uf_emit = _texto(emit, "enderEmit", "UF")

    cnpj_rem = _doc_ator(rem)
    nome_rem = _texto(rem, "xNome")
    cnpj_dest = _doc_ator(dest)
    nome_dest = _texto(dest, "xNome")
    cnpj_exped = _doc_ator(exped)
    nome_exped = _texto(exped, "xNome")
    cnpj_receb = _doc_ator(receb)
    nome_receb = _texto(receb, "xNome")

    # Resolução do tomador (toma3 aponta para rem/exped/receb/dest; toma4 traz dados próprios; CT-e OS usa <toma>)
    cnpj_toma = ""
    nome_toma = ""
    toma4 = _filho(ide, "toma4")
    toma3 = _filho(ide, "toma3")
    toma_os = _filho(inf_cte, "toma")
    if toma4 is not None:
        cnpj_toma = _doc_ator(toma4)
        nome_toma = _texto(toma4, "xNome")
    elif toma3 is not None:
        cod_toma = _texto(toma3, "toma")
        if cod_toma == "0":
            cnpj_toma, nome_toma = cnpj_rem, nome_rem
        elif cod_toma == "1":
            cnpj_toma, nome_toma = cnpj_exped, nome_exped
        elif cod_toma == "2":
            cnpj_toma, nome_toma = cnpj_receb, nome_receb
        elif cod_toma == "3":
            cnpj_toma, nome_toma = cnpj_dest, nome_dest
    elif toma_os is not None:
        cnpj_toma = _doc_ator(toma_os)
        nome_toma = _texto(toma_os, "xNome")

    # Terceiros autorizados (autXML)
    cnpjs_aut_xml: set[str] = set()
    for filho in inf_cte:
        if isinstance(filho.tag, str) and etree.QName(filho).localname == "autXML":
            d_aut = _doc_ator(filho)
            if d_aut:
                cnpjs_aut_xml.add(d_aut)

    cnpjs_norm = {normalizar_cnpj(c) for c in (cnpjs_empresa or []) if c}
    raizes_norm = {c[:8] for c in cnpjs_norm if len(c) == 14}
    papel = _identificar_papel_empresa(
        cnpjs_empresa=cnpjs_norm,
        raizes_empresa=raizes_norm,
        cnpj_tomador=cnpj_toma,
        cnpj_dest=cnpj_dest,
        cnpj_rem=cnpj_rem,
        cnpj_exped=cnpj_exped,
        cnpj_receb=cnpj_receb,
        cnpj_emit=cnpj_emit,
        cnpjs_aut_xml=cnpjs_aut_xml,
    )

    # Chaves de NF-e transportadas (infCTeNorm/infDoc/infNFe/chave)
    chaves_nfe: list[str] = []
    chaves_ocultas = False
    inf_doc = _filho(inf_cte, "infCTeNorm", "infDoc")
    if inf_doc is not None:
        for filho in inf_doc:
            if isinstance(filho.tag, str) and etree.QName(filho).localname == "infNFe":
                ch = _texto(filho, "chave")
                if ch == CHAVE_SIGILO_TERCEIRO:
                    chaves_ocultas = True
                elif ch:
                    chaves_nfe.append(ch)

    # Situação pelo protocolo
    cstat_prot = _texto(inf_prot, "cStat")
    situacao = "CANCELADA" if cstat_prot in ("101", "135") else "AUTORIZADA"

    v_ibs = _float(g_ibscbs, "vIBS")
    if v_ibs == 0.0 and g_ibscbs is not None:
        v_ibs = _float(g_ibscbs, "gIBSUF", "vIBSUF") + _float(g_ibscbs, "gIBSMun", "vIBSMun")
    v_cbs = _float(g_ibscbs, "gCBS", "vCBS")

    return DadosCTe(
        chave_acesso=chave,
        modelo=modelo,
        numero=numero,
        serie=serie,
        tp_cte=tp_cte,
        modal=modal,
        data_emissao=data_emissao,
        cnpj_emitente=cnpj_emit,
        nome_emitente=nome_emit,
        uf_emitente=uf_emit,
        cnpj_remetente=cnpj_rem,
        nome_remetente=nome_rem,
        cnpj_destinatario=cnpj_dest,
        nome_destinatario=nome_dest,
        cnpj_tomador=cnpj_toma,
        nome_tomador=nome_toma,
        papel_empresa=papel,
        uf_inicio=_texto(ide, "UFIni"),
        mun_inicio=_texto(ide, "xMunIni"),
        uf_fim=_texto(ide, "UFFim"),
        mun_fim=_texto(ide, "xMunFim"),
        valor_prestacao=_float(v_prest, "vTPrest"),
        valor_receber=_float(v_prest, "vRec"),
        valor_icms=_float(icms_grupo, "vICMS"),
        valor_ibs=v_ibs,
        valor_cbs=v_cbs,
        situacao=situacao,
        chaves_nfe=chaves_nfe,
        chaves_nfe_ocultas=chaves_ocultas,
        protocolo=_texto(inf_prot, "nProt"),
    )


def parsear_evento_cte(xml_original: str) -> DadosEventoCTe:
    """Interpreta procEventoCTe / eventoCTe (cancelamento 110111, CC-e 110110, entrega, desacordo, etc.)."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserCTe(f"XML de evento CT-e malformado: {exc}") from exc

    tag = etree.QName(raiz).localname
    inf_ev = _filho(raiz, "eventoCTe", "infEvento") if tag == "procEventoCTe" else _filho(raiz, "infEvento")
    ret_ev = _filho(raiz, "retEventoCTe", "infEvento") if tag == "procEventoCTe" else None
    det_ev = _filho(inf_ev, "detEvento")

    seq_txt = _texto(inf_ev, "nSeqEvento") or "1"
    just = ""
    desc = ""
    if det_ev is not None:
        inner = _primeiro_filho_elemento(det_ev)
        desc = _texto(inner, "descEvento") or _texto(det_ev, "descEvento")
        just = _texto(inner, "xJust") or _texto(inner, "xObs") or _texto(det_ev, "xJust")
    if not desc:
        desc = _texto(ret_ev, "xEvento")

    return DadosEventoCTe(
        chave_acesso=_texto(inf_ev, "chCTe") or _texto(ret_ev, "chCTe"),
        tp_evento=_texto(inf_ev, "tpEvento") or _texto(ret_ev, "tpEvento"),
        sequencia=int(seq_txt) if seq_txt.isdigit() else 1,
        c_orgao=_texto(inf_ev, "cOrgao") or _texto(ret_ev, "cOrgao"),
        data_evento=_texto(inf_ev, "dhEvento") or _texto(ret_ev, "dhRegEvento"),
        descricao=desc,
        justificativa=just,
        protocolo=_texto(ret_ev, "nProt"),
    )


def extrair_detalhes_completos_cte(
    xml_original: str,
    cnpjs_empresa: list[str] | set[str] | None = None,
) -> dict:
    """Extrai estrutura detalhada do CT-e para exibição no modal de detalhes."""
    d = parsear_cte(xml_original, cnpjs_empresa=cnpjs_empresa)
    raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    tag = etree.QName(raiz).localname
    cte_el = _filho(raiz, "CTe") if tag == "cteProc" else raiz
    inf_cte = _filho(cte_el, "infCte")
    ide = _filho(inf_cte, "ide")
    v_prest = _filho(inf_cte, "vPrest")
    inf_carga = _filho(inf_cte, "infCTeNorm", "infCarga")
    rodo = _filho(inf_cte, "infCTeNorm", "infModal", "rodo")

    componentes: list[dict] = []
    if v_prest is not None:
        for filho in v_prest:
            if isinstance(filho.tag, str) and etree.QName(filho).localname == "Comp":
                componentes.append({"nome": _texto(filho, "xNome"), "valor": _float(filho, "vComp")})

    def _fmt_d(doc: str) -> str:
        return formatar_cnpj(doc) if len(doc) == 14 else doc

    return {
        "modelo": d.modelo,
        "aviso_modelo": (
            f"Documento modelo {d.modelo} (fora do modelo 57 padrão). O XML original foi preservado."
            if d.modelo != "57"
            else ""
        ),
        "identificacao": {
            "chave_acesso": d.chave_acesso,
            "numero": d.numero,
            "serie": d.serie,
            "tp_cte": MAPA_TP_CTE.get(d.tp_cte, d.tp_cte),
            "modal": MAPA_MODAL_CTE.get(d.modal, d.modal),
            "data_emissao": d.data_emissao,
            "cfop": _texto(ide, "CFOP"),
            "nat_op": _texto(ide, "natOp"),
            "protocolo": d.protocolo,
            "papel_empresa": d.papel_empresa,
            "origem": f"{d.mun_inicio} - {d.uf_inicio}".strip(" -"),
            "destino": f"{d.mun_fim} - {d.uf_fim}".strip(" -"),
        },
        "emitente": {"documento": _fmt_d(d.cnpj_emitente), "nome": d.nome_emitente, "uf": d.uf_emitente},
        "remetente": {"documento": _fmt_d(d.cnpj_remetente), "nome": d.nome_remetente},
        "destinatario": {"documento": _fmt_d(d.cnpj_destinatario), "nome": d.nome_destinatario},
        "tomador": {"documento": _fmt_d(d.cnpj_tomador), "nome": d.nome_tomador},
        "carga": {
            "produto_predominante": _texto(inf_carga, "proPred"),
            "valor_carga": _float(inf_carga, "vCarga"),
            "rntrc": _texto(rodo, "RNTRC"),
        },
        "totais": {
            "valor_prestacao": d.valor_prestacao,
            "valor_receber": d.valor_receber,
            "valor_icms": d.valor_icms,
            "valor_ibs": d.valor_ibs,
            "valor_cbs": d.valor_cbs,
        },
        "componentes": componentes,
        "chaves_nfe": d.chaves_nfe,
        "chaves_nfe_ocultas": d.chaves_nfe_ocultas,
    }


MAPA_TP_SERV_CTE = {
    "0": "Normal",
    "1": "Subcontratação",
    "2": "Redespacho",
    "3": "Redespacho Intermediário",
    "4": "Serviço Vinculado a Multimodal",
}

MAPA_UNID_CARGA = {
    "00": "M3",
    "01": "KG",
    "02": "TON",
    "03": "UNIDADE",
    "04": "LITROS",
    "05": "MMBTU",
}

MAPA_CST_ICMS_CTE = {
    "00": "00 - Tributação normal ICMS",
    "20": "20 - Tributação com BC reduzida",
    "40": "40 - ICMS isenção",
    "41": "41 - ICMS não tributado",
    "51": "51 - ICMS diferido",
    "60": "60 - ICMS cobrado por ST",
    "90": "90 - ICMS Outros",
    "SN": "Simples Nacional",
}


def _float_opt(elem: etree._Element | None, *caminhos: str) -> float | None:
    txt = _texto(elem, *caminhos)
    if not txt:
        return None
    try:
        return float(txt.replace(",", "."))
    except ValueError:
        return None


def _extrair_bloco_ator(elem: etree._Element | None, tag_ender: str) -> dict:
    if elem is None:
        return {
            "nome": "",
            "documento": "",
            "ie": "",
            "logradouro": "",
            "numero": "",
            "complemento": "",
            "bairro": "",
            "municipio": "",
            "uf": "",
            "cep": "",
            "pais": "",
            "fone": "",
        }
    end = _filho(elem, tag_ender)
    return {
        "nome": _texto(elem, "xNome"),
        "documento": _doc_ator(elem),
        "ie": _texto(elem, "IE"),
        "logradouro": _texto(end, "xLgr"),
        "numero": _texto(end, "nro"),
        "complemento": _texto(end, "xCpl"),
        "bairro": _texto(end, "xBairro"),
        "municipio": _texto(end, "xMun"),
        "uf": _texto(end, "UF"),
        "cep": _texto(end, "CEP"),
        "pais": _texto(end, "xPais") or ("BRASIL" if _texto(end, "UF") else ""),
        "fone": _texto(elem, "fone") or _texto(end, "fone"),
    }


def extrair_dados_dacte(xml_original: str) -> dict:
    """Extrai todos os campos oficiais do XML completo do CT-e (modelo 57) para o DACTE."""
    d = parsear_cte(xml_original)
    if d.modelo != "57":
        raise ErroParserCTe(
            f"O DACTE padrão é exclusivo para CT-e modelo 57 (este documento é modelo {d.modelo}). "
            "O XML original foi preservado no banco."
        )

    raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    tag = etree.QName(raiz).localname
    cte_el = _filho(raiz, "CTe") if tag == "cteProc" else raiz
    inf_cte = _filho(cte_el, "infCte")
    inf_supl = _filho(cte_el, "infCTeSupl")
    inf_prot = _filho(raiz, "protCTe", "infProt") if tag == "cteProc" else None

    ide = _filho(inf_cte, "ide")
    compl = _filho(inf_cte, "compl")
    emit = _filho(inf_cte, "emit")
    rem = _filho(inf_cte, "rem")
    dest = _filho(inf_cte, "dest")
    exped = _filho(inf_cte, "exped")
    receb = _filho(inf_cte, "receb")
    v_prest = _filho(inf_cte, "vPrest")
    imp = _filho(inf_cte, "imp")
    icms_grupo = _primeiro_filho_elemento(_filho(imp, "ICMS"))
    ibscbs = _filho(imp, "IBSCBS")
    g_ibscbs = _filho(ibscbs, "gIBSCBS")
    inf_norm = _filho(inf_cte, "infCTeNorm")
    inf_carga = _filho(inf_norm, "infCarga")
    inf_doc = _filho(inf_norm, "infDoc")
    inf_modal = _filho(inf_norm, "infModal")

    emit_d = _extrair_bloco_ator(emit, "enderEmit")
    rem_d = _extrair_bloco_ator(rem, "enderReme")
    dest_d = _extrair_bloco_ator(dest, "enderDest")
    exped_d = _extrair_bloco_ator(exped, "enderExped")
    receb_d = _extrair_bloco_ator(receb, "enderReceb")

    # Tomador do serviço
    toma4 = _filho(ide, "toma4")
    toma3 = _filho(ide, "toma3")
    toma_label = "Outros"
    if toma4 is not None:
        toma_d = _extrair_bloco_ator(toma4, "enderToma")
        toma_label = "Outros"
    elif toma3 is not None:
        cod = _texto(toma3, "toma")
        mapa_t = {
            "0": ("Remetente", rem_d),
            "1": ("Expedidor", exped_d),
            "2": ("Recebedor", receb_d),
            "3": ("Destinatário", dest_d),
        }
        toma_label, toma_d = mapa_t.get(cod, ("Destinatário", dest_d))
    else:
        toma_d = dest_d

    # Medidas da carga
    medidas: list[dict] = []
    if inf_carga is not None:
        for ch in inf_carga:
            if isinstance(ch.tag, str) and etree.QName(ch).localname == "infQ":
                c_unid = _texto(ch, "cUnid")
                medidas.append(
                    {
                        "unidade": MAPA_UNID_CARGA.get(c_unid, c_unid),
                        "tipo_medida": _texto(ch, "tpMed"),
                        "quantidade": _float(ch, "qCarga"),
                    }
                )

    # Componentes do valor
    componentes: list[dict] = []
    if v_prest is not None:
        for ch in v_prest:
            if isinstance(ch.tag, str) and etree.QName(ch).localname == "Comp":
                componentes.append({"nome": _texto(ch, "xNome"), "valor": _float(ch, "vComp")})

    # Impostos ICMS + IBS/CBS (NT 2026.002)
    icms_tag = etree.QName(icms_grupo).localname if icms_grupo is not None else ""
    cst_icms = "SN" if icms_tag == "ICMSSN" else _texto(icms_grupo, "CST")
    g_ibs_uf = _filho(g_ibscbs, "gIBSUF")
    g_ibs_mun = _filho(g_ibscbs, "gIBSMun")
    g_cbs = _filho(g_ibscbs, "gCBS")

    p_ibs_uf = _float_opt(g_ibs_uf, "gRed", "pAliqEfet")
    if p_ibs_uf is None:
        p_ibs_uf = _float_opt(g_ibs_uf, "pIBSUF")
    p_ibs_mun = _float_opt(g_ibs_mun, "gRed", "pAliqEfet")
    if p_ibs_mun is None:
        p_ibs_mun = _float_opt(g_ibs_mun, "pIBSMun")
    p_cbs = _float_opt(g_cbs, "gRed", "pAliqEfet")
    if p_cbs is None:
        p_cbs = _float_opt(g_cbs, "pCBS")

    # Documentos originários (NF-e / NF / Outros)
    docs_originarios: list[dict] = []
    chaves_ocultas = False
    if inf_doc is not None:
        for ch in inf_doc:
            if not isinstance(ch.tag, str):
                continue
            ln = etree.QName(ch).localname
            if ln == "infNFe":
                chave_nf = _texto(ch, "chave")
                if chave_nf == CHAVE_SIGILO_TERCEIRO:
                    chaves_ocultas = True
                    docs_originarios.append(
                        {"tipo": "NFE", "chave_ou_cnpj": "Indisponível (sigilo fiscal — terceiro autorizado)", "serie_num": "-"}
                    )
                elif len(chave_nf) == 44:
                    docs_originarios.append(
                        {
                            "tipo": "NFE",
                            "chave_ou_cnpj": chave_nf,
                            "serie_num": f"{chave_nf[22:25]}/{chave_nf[25:34]}",
                        }
                    )
                elif chave_nf:
                    docs_originarios.append({"tipo": "NFE", "chave_ou_cnpj": chave_nf, "serie_num": "-"})
            elif ln == "infNF":
                docs_originarios.append(
                    {
                        "tipo": "NF",
                        "chave_ou_cnpj": _texto(ch, "nDoc"),
                        "serie_num": f"{_texto(ch, 'serie')}/{_texto(ch, 'nDoc')}",
                    }
                )
            elif ln == "infOutros":
                docs_originarios.append(
                    {
                        "tipo": "OUTROS",
                        "chave_ou_cnpj": _texto(ch, "descOutros") or _texto(ch, "nDoc"),
                        "serie_num": _texto(ch, "nDoc") or "-",
                    }
                )

    # Dados do modal (Rodoviário e demais)
    rodo = _filho(inf_modal, "rodo")
    modal_info = {
        "rntrc": _texto(rodo, "RNTRC"),
        "ciot": "",
        "d_prev": "",
    }
    if rodo is not None:
        occ = _filho(rodo, "occ")
        if occ is not None:
            modal_info["d_prev"] = _texto(occ, "dEmi")

    # Observações (xObs + ObsCont + ObsFisco)
    obs_linhas: list[str] = []
    if compl is not None:
        x_obs = _texto(compl, "xObs")
        if x_obs:
            obs_linhas.append(x_obs)
        for ch in compl:
            if not isinstance(ch.tag, str):
                continue
            ln = etree.QName(ch).localname
            if ln in ("ObsCont", "ObsFisco"):
                campo = (ch.get("xCampo") or "").strip()
                txt = _texto(ch, "xTexto")
                if txt:
                    obs_linhas.append(f"{campo}: {txt}" if campo else txt)

    return {
        "identificacao": {
            "chave_acesso": d.chave_acesso,
            "modelo": d.modelo,
            "serie": d.serie,
            "numero": d.numero,
            "dh_emi": d.data_emissao,
            "tp_cte": d.tp_cte,
            "tp_cte_nome": MAPA_TP_CTE.get(d.tp_cte, d.tp_cte),
            "tp_serv": _texto(ide, "tpServ") or "0",
            "tp_serv_nome": MAPA_TP_SERV_CTE.get(_texto(ide, "tpServ") or "0", "Normal"),
            "modal": d.modal,
            "modal_nome": MAPA_MODAL_CTE.get(d.modal, d.modal),
            "tp_amb": _texto(ide, "tpAmb") or "1",
            "cfop": _texto(ide, "CFOP"),
            "nat_op": _texto(ide, "natOp"),
            "mun_inicio": d.mun_inicio,
            "uf_inicio": d.uf_inicio,
            "mun_fim": d.mun_fim,
            "uf_fim": d.uf_fim,
            "toma_label": toma_label,
            "isuf_dest": _texto(dest, "ISUF"),
            "protocolo": d.protocolo,
            "dh_recbto": _texto(inf_prot, "dhRecbto"),
            "qr_code": _texto(inf_supl, "qrCodCTe"),
        },
        "emitente": emit_d,
        "remetente": rem_d,
        "destinatario": dest_d,
        "expedidor": exped_d,
        "recebedor": receb_d,
        "tomador": toma_d,
        "carga": {
            "pro_pred": _texto(inf_carga, "proPred"),
            "x_out_cat": _texto(inf_carga, "xOutCat"),
            "v_carga": _float(inf_carga, "vCarga"),
            "medidas": medidas,
        },
        "prestacao": {
            "v_tprest": d.valor_prestacao,
            "v_rec": d.valor_receber,
            "componentes": componentes,
        },
        "impostos": {
            "cst_icms": cst_icms,
            "cst_icms_desc": MAPA_CST_ICMS_CTE.get(cst_icms, cst_icms),
            "v_bc": _float(icms_grupo, "vBC"),
            "p_icms": _float_opt(icms_grupo, "pICMS"),
            "v_icms": d.valor_icms,
            "p_red_bc": _float_opt(icms_grupo, "pRedBC"),
            "v_icms_st": _float(icms_grupo, "vICMSSTRet"),
            "tem_ibscbs": ibscbs is not None,
            "ibscbs_cst": _texto(ibscbs, "CST"),
            "ibscbs_c_class_trib": _texto(ibscbs, "cClassTrib"),
            "ibscbs_v_bc": _float(g_ibscbs, "vBC"),
            "p_ibs_uf": p_ibs_uf,
            "v_ibs_uf": _float(g_ibs_uf, "vIBSUF"),
            "p_ibs_mun": p_ibs_mun,
            "v_ibs_mun": _float(g_ibs_mun, "vIBSMun"),
            "v_ibs": d.valor_ibs,
            "p_cbs": p_cbs,
            "v_cbs": d.valor_cbs,
            "v_tot_dfe": _float_opt(imp, "vTotDFe"),
        },
        "documentos": docs_originarios,
        "chaves_nfe_ocultas": chaves_ocultas,
        "modal_info": modal_info,
        "observacoes": obs_linhas,
    }
