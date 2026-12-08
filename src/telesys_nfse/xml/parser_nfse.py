"""Parser XML da NFS-e Nacional conforme XSD v1.00/v1.01 (TCNFSe / TCInfNFSe / TCInfDPS)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable

from lxml import etree

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj

PARSER_SEGURO = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
NS_NFSE = "http://www.sped.fazenda.gov.br/nfse"


class ErroParserXML(Exception):
    """Erro ao interpretar um XML de NFS-e ou evento."""


@dataclass
class DadosNFSe:
    chave_acesso: str
    numero: str
    serie: str
    data_emissao: str
    competencia: str
    cnpj_prestador: str
    nome_prestador: str
    cnpj_tomador: str
    nome_tomador: str
    cnpj_intermediario: str
    nome_intermediario: str
    papel_empresa: str
    codigo_municipio: str
    municipio: str
    uf: str
    valor_servicos: float
    valor_iss: float
    iss_retido: bool
    valor_retencoes: float
    valor_liquido: float
    valor_ibs: float
    valor_cbs: float
    chave_substituida: str | None = None
    descricao_servico: str = ""
    codigo_tributacao_nacional: str = ""

    def para_dict(self) -> dict:
        return asdict(self)


def _filho(elem: etree._Element | None, *caminho: str) -> etree._Element | None:
    """Navega por filhos ignorando prefixo de namespace."""
    atual = elem
    for tag in caminho:
        if atual is None:
            return None
        encontrado = atual.find(f"{{{NS_NFSE}}}{tag}")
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


def _documento_pessoa(elem_pessoa: etree._Element | None) -> str:
    if elem_pessoa is None:
        return ""
    doc = _texto(elem_pessoa, "CNPJ") or _texto(elem_pessoa, "CPF") or _texto(elem_pessoa, "NIF")
    return normalizar_cnpj(doc)


def determinar_papel_empresa(
    *,
    cnpj_prestador: str,
    cnpj_tomador: str,
    cnpj_intermediario: str,
    cnpjs_empresa: Iterable[str] | None = None,
    raiz_empresa: str | None = None,
) -> str:
    """Identifica se a nossa empresa é TOMADORA, INTERMEDIARIA ou EMITENTE da nota."""
    cnpjs_norm = {normalizar_cnpj(c) for c in (cnpjs_empresa or []) if c}
    raiz_norm = normalizar_cnpj(raiz_empresa or "")[:8] if raiz_empresa else ""

    def corresponde(doc: str) -> bool:
        if not doc:
            return False
        if doc in cnpjs_norm:
            return True
        if raiz_norm and len(doc) == 14 and doc[:8] == raiz_norm:
            return True
        return False

    if corresponde(cnpj_tomador):
        return "TOMADORA"
    if corresponde(cnpj_intermediario):
        return "INTERMEDIARIA"
    if corresponde(cnpj_prestador):
        return "EMITENTE"
    return "OUTRO"


def _calcular_retencoes_fallback(
    inf_dps: etree._Element | None,
    valor_iss: float,
    iss_retido: bool,
) -> float:
    total = valor_iss if iss_retido else 0.0
    trib_fed = _filho(inf_dps, "valores", "trib", "tribFed")
    if trib_fed is not None:
        total += _float(trib_fed, "vRetCP")
        total += _float(trib_fed, "vRetIRRF")
        total += _float(trib_fed, "vRetCSLL")
        piscofins = _filho(trib_fed, "piscofins")
        if piscofins is not None:
            tp_ret = _texto(piscofins, "tpRetPisCofins")
            # Conforme TSTipoRetPISCofins no XSD v1.01
            if tp_ret in ("1", "3", "4", "5", "7"):
                total += _float(piscofins, "vPis")
            if tp_ret in ("1", "3", "4", "6", "9"):
                total += _float(piscofins, "vCofins")
    return round(total, 2)


def parsear_nfse_xml(
    xml_original: str,
    *,
    chave_acesso_fallback: str = "",
    cnpjs_empresa: Iterable[str] | None = None,
    raiz_empresa: str | None = None,
) -> DadosNFSe:
    """Extrai os campos estruturados da NFS-e para indexação e filtros no SQLite."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserXML(f"XML de NFS-e malformado: {exc}") from exc

    inf_nfse = _filho(raiz, "infNFSe")
    if inf_nfse is None:
        raise ErroParserXML("Elemento <infNFSe> não encontrado no XML.")

    id_attr = (inf_nfse.get("Id") or "").strip()
    if id_attr.upper().startswith("NFS") and len(id_attr) > 3:
        chave = id_attr[3:]
    else:
        chave = chave_acesso_fallback.strip()

    inf_dps = _filho(inf_nfse, "DPS", "infDPS")
    emit = _filho(inf_nfse, "emit")
    prest = _filho(inf_dps, "prest")
    toma = _filho(inf_dps, "toma")
    interm = _filho(inf_dps, "interm")

    numero = _texto(inf_nfse, "nNFSe") or _texto(inf_dps, "nDPS")
    serie = _texto(inf_dps, "serie")
    data_emissao = _texto(inf_dps, "dhEmi") or _texto(inf_nfse, "dhProc")
    competencia = _texto(inf_dps, "dCompet") or (data_emissao[:10] if len(data_emissao) >= 10 else "")

    cnpj_prestador = _documento_pessoa(prest) or _documento_pessoa(emit)
    nome_prestador = _texto(prest, "xNome") or _texto(emit, "xNome")
    cnpj_tomador = _documento_pessoa(toma)
    nome_tomador = _texto(toma, "xNome")
    cnpj_intermediario = _documento_pessoa(interm)
    nome_intermediario = _texto(interm, "xNome")

    papel = determinar_papel_empresa(
        cnpj_prestador=cnpj_prestador,
        cnpj_tomador=cnpj_tomador,
        cnpj_intermediario=cnpj_intermediario,
        cnpjs_empresa=cnpjs_empresa,
        raiz_empresa=raiz_empresa,
    )

    codigo_municipio = (
        _texto(inf_nfse, "cLocIncid")
        or _texto(inf_dps, "serv", "locPrest", "cLocPrestacao")
        or _texto(inf_dps, "cLocEmi")
        or _texto(emit, "enderNac", "cMun")
    )
    municipio = (
        _texto(inf_nfse, "xLocIncid")
        or _texto(inf_nfse, "xLocPrestacao")
        or _texto(inf_nfse, "xLocEmi")
    )
    uf = _texto(emit, "enderNac", "UF")

    valores_nfse = _filho(inf_nfse, "valores")
    valor_servicos = _float(inf_dps, "valores", "vServPrest", "vServ")
    valor_iss = _float(valores_nfse, "vISSQN")

    tp_ret_iss = _texto(inf_dps, "valores", "trib", "tribMun", "tpRetISSQN")
    iss_retido = tp_ret_iss in ("2", "3")

    if _filho(valores_nfse, "vTotalRet") is not None:
        valor_retencoes = _float(valores_nfse, "vTotalRet")
    else:
        valor_retencoes = _calcular_retencoes_fallback(inf_dps, valor_iss, iss_retido)

    if _filho(valores_nfse, "vLiq") is not None:
        valor_liquido = _float(valores_nfse, "vLiq")
    else:
        valor_liquido = round(max(0.0, valor_servicos - valor_retencoes), 2)

    # Grupos IBS e CBS (NT 009 / XSD v1.01)
    valor_ibs = _float(inf_nfse, "IBSCBS", "totCIBS", "gIBS", "vIBSTot")
    valor_cbs = _float(inf_nfse, "IBSCBS", "totCIBS", "gCBS", "vCBS")

    chave_substituida = _texto(inf_dps, "subst", "chSubstda") or None
    descricao_servico = _texto(inf_dps, "serv", "cServ", "xDescServ")
    codigo_trib_nac = _texto(inf_dps, "serv", "cServ", "cTribNac")

    return DadosNFSe(
        chave_acesso=chave,
        numero=numero,
        serie=serie,
        data_emissao=data_emissao,
        competencia=competencia,
        cnpj_prestador=cnpj_prestador,
        nome_prestador=nome_prestador,
        cnpj_tomador=cnpj_tomador,
        nome_tomador=nome_tomador,
        cnpj_intermediario=cnpj_intermediario,
        nome_intermediario=nome_intermediario,
        papel_empresa=papel,
        codigo_municipio=codigo_municipio,
        municipio=municipio,
        uf=uf,
        valor_servicos=valor_servicos,
        valor_iss=valor_iss,
        iss_retido=iss_retido,
        valor_retencoes=valor_retencoes,
        valor_liquido=valor_liquido,
        valor_ibs=valor_ibs,
        valor_cbs=valor_cbs,
        chave_substituida=chave_substituida,
        descricao_servico=descricao_servico,
        codigo_tributacao_nacional=codigo_trib_nac,
    )


def extrair_detalhes_completos_nfse(xml_original: str) -> dict:
    """Extrai detalhes completos da NFS-e exclusivamente a partir do XML para exibição na tela."""
    dados = parsear_nfse_xml(xml_original)
    raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    inf_nfse = _filho(raiz, "infNFSe")
    inf_dps = _filho(inf_nfse, "DPS", "infDPS")
    emit = _filho(inf_nfse, "emit")
    toma = _filho(inf_dps, "toma")
    interm = _filho(inf_dps, "interm")
    valores_nfse = _filho(inf_nfse, "valores")
    trib_fed = _filho(inf_dps, "valores", "trib", "tribFed")

    return {
        "identificacao": {
            "chave_acesso": dados.chave_acesso,
            "numero": dados.numero,
            "serie": dados.serie,
            "numero_dps": _texto(inf_dps, "nDPS"),
            "data_emissao": dados.data_emissao,
            "data_processamento": _texto(inf_nfse, "dhProc"),
            "competencia": dados.competencia,
            "municipio_emissao": _texto(inf_nfse, "xLocEmi"),
            "municipio_prestacao": _texto(inf_nfse, "xLocPrestacao"),
            "municipio_incidencia": _texto(inf_nfse, "xLocIncid"),
            "uf": dados.uf,
            "chave_substituida": dados.chave_substituida,
        },
        "prestador": {
            "documento": formatar_cnpj(dados.cnpj_prestador) if len(dados.cnpj_prestador) == 14 else dados.cnpj_prestador,
            "nome": dados.nome_prestador,
            "inscricao_municipal": _texto(inf_dps, "prest", "IM") or _texto(emit, "IM"),
            "endereco": " ".join(
                p
                for p in [
                    _texto(emit, "enderNac", "xLgr"),
                    _texto(emit, "enderNac", "nro"),
                    _texto(emit, "enderNac", "xBairro"),
                    _texto(emit, "enderNac", "UF"),
                    _texto(emit, "enderNac", "CEP"),
                ]
                if p
            ),
        },
        "tomador": {
            "documento": formatar_cnpj(dados.cnpj_tomador) if len(dados.cnpj_tomador) == 14 else dados.cnpj_tomador,
            "nome": dados.nome_tomador,
            "email": _texto(toma, "email"),
            "endereco": " ".join(
                p
                for p in [
                    _texto(toma, "end", "xLgr"),
                    _texto(toma, "end", "nro"),
                    _texto(toma, "end", "xBairro"),
                    _texto(toma, "end", "endNac", "CEP"),
                ]
                if p
            ),
        },
        "intermediario": {
            "documento": formatar_cnpj(dados.cnpj_intermediario)
            if len(dados.cnpj_intermediario) == 14
            else dados.cnpj_intermediario,
            "nome": dados.nome_intermediario,
        }
        if dados.cnpj_intermediario or dados.nome_intermediario
        else None,
        "servico": {
            "codigo_tributacao_nacional": dados.codigo_tributacao_nacional,
            "descricao_tributacao_nacional": _texto(inf_nfse, "xTribNac"),
            "descricao_servico": dados.descricao_servico,
            "informacoes_complementares": _texto(inf_nfse, "xOutInf"),
        },
        "valores": {
            "valor_servicos": dados.valor_servicos,
            "base_calculo": _float(valores_nfse, "vBC"),
            "aliquota_iss": _float(valores_nfse, "pAliqAplic")
            or _float(inf_dps, "valores", "trib", "tribMun", "pAliq"),
            "valor_iss": dados.valor_iss,
            "iss_retido": dados.iss_retido,
            "ret_irrf": _float(trib_fed, "vRetIRRF"),
            "ret_cp": _float(trib_fed, "vRetCP"),
            "ret_csll": _float(trib_fed, "vRetCSLL"),
            "pis": _float(trib_fed, "piscofins", "vPis"),
            "cofins": _float(trib_fed, "piscofins", "vCofins"),
            "valor_retencoes": dados.valor_retencoes,
            "valor_liquido": dados.valor_liquido,
            "valor_ibs": dados.valor_ibs,
            "valor_cbs": dados.valor_cbs,
        },
    }
