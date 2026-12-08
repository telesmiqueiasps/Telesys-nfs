"""Parser XML de Eventos da NFS-e Nacional conforme tiposEventos_v1.01.xsd."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from lxml import etree

from telesys_nfse.xml.parser_nfse import PARSER_SEGURO, ErroParserXML, _filho, _texto

# Mapeamento oficial dos elementos de evento (XSD v1.01 -> enum TipoEvento do ADN)
MAPA_TAG_TIPO_EVENTO: dict[str, str] = {
    "e101101": "CANCELAMENTO",
    "e105102": "CANCELAMENTO_POR_SUBSTITUICAO",
    "e101103": "SOLICITACAO_CANCELAMENTO_ANALISE_FISCAL",
    "e105104": "CANCELAMENTO_DEFERIDO_ANALISE_FISCAL",
    "e105105": "CANCELAMENTO_INDEFERIDO_ANALISE_FISCAL",
    "e202201": "CONFIRMACAO_PRESTADOR",
    "e203202": "CONFIRMACAO_TOMADOR",
    "e204203": "CONFIRMACAO_INTERMEDIARIO",
    "e205204": "CONFIRMACAO_TACITA",
    "e202205": "REJEICAO_PRESTADOR",
    "e203206": "REJEICAO_TOMADOR",
    "e204207": "REJEICAO_INTERMEDIARIO",
    "e205208": "ANULACAO_REJEICAO",
    "e305101": "CANCELAMENTO_POR_OFICIO",
    "e305102": "BLOQUEIO_POR_OFICIO",
    "e305103": "DESBLOQUEIO_POR_OFICIO",
}


@dataclass
class DadosEvento:
    chave_acesso: str
    codigo_evento: str
    tipo_evento: str
    sequencia: int
    data_evento: str
    descricao: str
    protocolo: str
    chave_substituta: str | None = None

    def para_dict(self) -> dict:
        return asdict(self)


def parsear_evento_xml(
    xml_original: str,
    *,
    chave_acesso_fallback: str = "",
    tipo_evento_fallback: str = "EVENTO",
    sequencia_fallback: int = 1,
) -> DadosEvento:
    """Interpreta um XML de evento (<evento>) conforme tiposEventos_v1.01.xsd."""
    try:
        raiz = etree.fromstring(xml_original.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroParserXML(f"XML de evento malformado: {exc}") from exc

    inf_evento = _filho(raiz, "infEvento")
    inf_ped_reg = _filho(inf_evento, "pedRegEvento", "infPedReg")

    chave = _texto(inf_ped_reg, "chNFSe") or chave_acesso_fallback.strip()
    seq_txt = _texto(inf_evento, "nSeqEvento")
    try:
        sequencia = int(seq_txt) if seq_txt else int(sequencia_fallback)
    except ValueError:
        sequencia = int(sequencia_fallback)

    data_evento = _texto(inf_ped_reg, "dhEvento") or _texto(inf_evento, "dhProc")
    protocolo = (inf_evento.get("Id") if inf_evento is not None else None) or _texto(inf_evento, "nDFSe")

    codigo_encontrado = ""
    tipo_evento = tipo_evento_fallback
    descricao = ""
    chave_substituta: str | None = None

    if inf_ped_reg is not None:
        for tag_ev, nome_enum in MAPA_TAG_TIPO_EVENTO.items():
            no_ev = _filho(inf_ped_reg, tag_ev)
            if no_ev is not None:
                codigo_encontrado = tag_ev
                tipo_evento = nome_enum
                x_desc = _texto(no_ev, "xDesc")
                x_motivo = _texto(no_ev, "xMotivo") or _texto(no_ev, "xProcAdm")
                if x_desc and x_motivo:
                    descricao = f"{x_desc} — {x_motivo}"
                else:
                    descricao = x_desc or x_motivo
                chave_substituta = _texto(no_ev, "chSubstituta") or None
                break

    return DadosEvento(
        chave_acesso=chave,
        codigo_evento=codigo_encontrado,
        tipo_evento=tipo_evento,
        sequencia=sequencia,
        data_evento=data_evento,
        descricao=descricao,
        protocolo=protocolo,
        chave_substituta=chave_substituta,
    )
