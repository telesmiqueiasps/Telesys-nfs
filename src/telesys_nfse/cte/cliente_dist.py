"""Cliente SOAP 1.2 + mTLS para o serviço CTeDistribuicaoDFe (NT 2015.002 v1.05)."""

from __future__ import annotations

import base64
import gzip
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from lxml import etree

from telesys_nfse.banco.repositorios.empresa_repo import normalizar_cnpj
from telesys_nfse.certificado.gerenciador import contexto_ssl_mtls
from telesys_nfse.config import AMBIENTES_CTE_VALIDOS, URLS_CTE_DIST

NS_CTE = "http://www.portalfiscal.inf.br/cte"
NS_WSDL_CTE = "http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe"
SOAP_ACTION_CTE = "http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe/cteDistDFeInteresse"

PARSER_SEGURO = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)

# Códigos de status oficiais da NT 2015.002 v1.05 (Seção 3 — Mensagens de Rejeição)
MENSAGENS_CSTAT_CTE: dict[str, str] = {
    "108": "Serviço paralisado momentaneamente (curto prazo) no Ambiente Nacional do CT-e.",
    "109": "Serviço paralisado sem previsão no Ambiente Nacional do CT-e.",
    "137": "Nenhum documento localizado para o CNPJ/CPF consultado.",
    "138": "Documento(s) localizado(s).",
    "214": "Rejeição 214: tamanho da mensagem excedeu o limite de 10 KB.",
    "215": "Rejeição 215: falha no schema XML da requisição.",
    "238": "Rejeição 238: versão dos dados superior à versão vigente.",
    "239": "Rejeição 239: versão dos dados não suportada.",
    "242": "Rejeição 242: falha no schema do cabeçalho.",
    "252": "Rejeição 252: ambiente informado diverge do ambiente do Web Service.",
    "280": "Rejeição 280: certificado transmissor inválido.",
    "281": "Rejeição 281: certificado transmissor vencido ou fora da validade.",
    "283": "Rejeição 283: erro na cadeia de certificação do certificado.",
    "284": "Rejeição 284: certificado transmissor revogado.",
    "285": "Rejeição 285: certificado transmissor não é ICP-Brasil.",
    "286": "Rejeição 286: erro no acesso à LCR do certificado transmissor.",
    "402": "Rejeição 402: XML com codificação diferente de UTF-8.",
    "404": "Rejeição 404: uso de prefixo de namespace não permitido.",
    "409": "Rejeição 409: campo cUF inexistente no cabeçalho SOAP.",
    "410": "Rejeição 410: UF informada não atendida pelo Web Service.",
    "411": "Rejeição 411: campo versaoDados inexistente no cabeçalho SOAP.",
    "472": "Rejeição 472: CPF consultado difere do CPF do Certificado Digital.",
    "473": "Rejeição 473: certificado transmissor sem CNPJ ou CPF (OID ICP-Brasil).",
    "489": "Rejeição 489: CNPJ informado inválido.",
    "490": "Rejeição 490: CPF informado inválido.",
    "589": "Rejeição 589: NSU informado superior ao maior NSU disponível no Ambiente Nacional.",
    "593": "Rejeição 593: CNPJ-Base consultado difere do CNPJ-Base do Certificado Digital.",
    "656": "Rejeição 656 (Consumo Indevido): aguarde pelo menos 1 hora antes de consultar novamente.",
}


class ErroCTeDist(Exception):
    """Erro de comunicação ou interpretação do serviço CTeDistribuicaoDFe."""


@dataclass
class DocZipCTe:
    nsu: int
    schema_xml: str
    conteudo_tipo: str  # CTE | EVENTO | OUTRO
    xml_original: str


@dataclass
class RespostaDistCTe:
    cstat: str
    xmotivo: str
    ult_nsu: int
    max_nsu: int
    dh_resp: str = ""
    documentos: list[DocZipCTe] = field(default_factory=list)


def _formatar_nsu_15(nsu: int) -> str:
    return f"{max(0, int(nsu)):015d}"


def _classificar_schema_cte(schema: str) -> str:
    s = (schema or "").lower()
    if "proceventocte" in s or "evento" in s:
        return "EVENTO"
    if "proccte" in s or "cteos" in s or "gtve" in s or "ctesimp" in s:
        return "CTE"
    return "OUTRO"


def montar_xml_dist_dfe_cte(
    *,
    ambiente: str,
    uf_autor: str,
    cnpj_ou_cpf: str,
    ult_nsu: int | None = None,
    cons_nsu: int | None = None,
) -> str:
    """Monta distDFeInt versao='1.00' sem prefixo de namespace (NT 2015.002 v1.05)."""
    if ambiente not in AMBIENTES_CTE_VALIDOS:
        raise ErroCTeDist(f"Ambiente CT-e inválido: {ambiente}")
    tp_amb = "1" if ambiente == "producao" else "2"
    doc = normalizar_cnpj(cnpj_ou_cpf)
    if len(doc) == 14:
        tag_doc = f"<CNPJ>{doc}</CNPJ>"
    elif len(doc) == 11:
        tag_doc = f"<CPF>{doc}</CPF>"
    else:
        raise ErroCTeDist("Informe um CNPJ (14 caracteres) ou CPF (11 dígitos) válido.")

    if cons_nsu is not None:
        bloco_consulta = f"<consNSU><NSU>{_formatar_nsu_15(cons_nsu)}</NSU></consNSU>"
    else:
        bloco_consulta = f"<distNSU><ultNSU>{_formatar_nsu_15(ult_nsu or 0)}</ultNSU></distNSU>"

    return (
        f'<distDFeInt xmlns="{NS_CTE}" versao="1.00">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<cUFAutor>{str(uf_autor).zfill(2)}</cUFAutor>"
        f"{tag_doc}"
        f"{bloco_consulta}"
        f"</distDFeInt>"
    )


def montar_envelope_soap_cte(xml_dist_dfe: str) -> str:
    """Envolve distDFeInt no envelope SOAP 1.2 para cteDistDFeInteresse."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        'xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
        "<soap12:Body>"
        f'<cteDistDFeInteresse xmlns="{NS_WSDL_CTE}">'
        f"<cteDadosMsg>{xml_dist_dfe}</cteDadosMsg>"
        "</cteDistDFeInteresse>"
        "</soap12:Body>"
        "</soap12:Envelope>"
    )


def _descompactar_doczip_cte(b64_txt: str) -> str:
    bruto = base64.b64decode(b64_txt.strip())
    xml_bytes = gzip.decompress(bruto)
    return xml_bytes.decode("utf-8")


def parsear_resposta_soap_cte(xml_resposta: bytes | str) -> RespostaDistCTe:
    """Extrai retDistDFeInt do envelope SOAP 1.2 e descompacta todos os docZip (Base64 + GZip)."""
    conteudo = xml_resposta.encode("utf-8") if isinstance(xml_resposta, str) else xml_resposta
    try:
        raiz = etree.fromstring(conteudo, parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroCTeDist(f"Resposta SOAP inválida do CTeDistribuicaoDFe: {exc}") from exc

    ret_el = None
    for elem in raiz.iter():
        if isinstance(elem.tag, str) and etree.QName(elem).localname == "retDistDFeInt":
            ret_el = elem
            break

    if ret_el is None:
        raise ErroCTeDist("Elemento retDistDFeInt não encontrado na resposta do Ambiente Nacional do CT-e.")

    def _txt(nome: str, padrao: str = "") -> str:
        for ch in ret_el:
            if isinstance(ch.tag, str) and etree.QName(ch).localname == nome:
                return (ch.text or "").strip()
        return padrao

    cstat = _txt("cStat")
    xmotivo = _txt("xMotivo") or MENSAGENS_CSTAT_CTE.get(cstat, "")
    ult_nsu_txt = _txt("ultNSU", "0")
    max_nsu_txt = _txt("maxNSU", "0")
    dh_resp = _txt("dhResp")

    docs: list[DocZipCTe] = []
    for elem in ret_el.iter():
        if isinstance(elem.tag, str) and etree.QName(elem).localname == "docZip":
            nsu_str = (elem.get("NSU") or "0").strip()
            schema = (elem.get("schema") or "").strip()
            b64_txt = (elem.text or "").strip()
            if not b64_txt:
                continue
            try:
                xml_orig = _descompactar_doczip_cte(b64_txt)
            except Exception as exc:
                raise ErroCTeDist(f"Falha ao descompactar docZip NSU {nsu_str}: {exc}") from exc
            docs.append(
                DocZipCTe(
                    nsu=int(nsu_str) if nsu_str.isdigit() else 0,
                    schema_xml=schema,
                    conteudo_tipo=_classificar_schema_cte(schema),
                    xml_original=xml_orig,
                )
            )

    return RespostaDistCTe(
        cstat=cstat,
        xmotivo=xmotivo,
        ult_nsu=int(ult_nsu_txt) if ult_nsu_txt.isdigit() else 0,
        max_nsu=int(max_nsu_txt) if max_nsu_txt.isdigit() else 0,
        dh_resp=dh_resp,
        documentos=docs,
    )


def descrever_cstat_cte(cstat: str, xmotivo: str = "") -> str:
    base = MENSAGENS_CSTAT_CTE.get(str(cstat or "").strip())
    if base:
        return base
    return f"Retorno SEFAZ CT-e cStat={cstat}: {xmotivo or 'sem descrição'}"


class ClienteCTeDist:
    """Cliente HTTP/SOAP 1.2 com mTLS para CTeDistribuicaoDFe (reaproveita TLS 1.2 + retry)."""

    def __init__(
        self,
        ambiente: str,
        *,
        caminho_pfx: Path | None = None,
        senha_pfx: str | None = None,
        http_client: httpx.Client | None = None,
        timeout: float = 35.0,
    ) -> None:
        if ambiente not in AMBIENTES_CTE_VALIDOS:
            raise ErroCTeDist(f"Ambiente CT-e inválido: {ambiente}")
        self.ambiente = ambiente
        self.url = URLS_CTE_DIST[ambiente]
        self.caminho_pfx = caminho_pfx
        self.senha_pfx = senha_pfx
        self._http_client_externo = http_client
        self.timeout = timeout

    def _enviar_soap(self, envelope: str) -> bytes:
        headers = {
            "Content-Type": f'application/soap+xml; charset=utf-8; action="{SOAP_ACTION_CTE}"',
            "Connection": "close",
        }
        payload = envelope.encode("utf-8")

        if self._http_client_externo is not None:
            resp = self._http_client_externo.post(self.url, content=payload, headers=headers, timeout=self.timeout)
            if resp.status_code >= 400:
                raise ErroCTeDist(f"Erro HTTP {resp.status_code} ao consultar CTeDistribuicaoDFe.")
            return resp.content

        if not self.caminho_pfx or not self.senha_pfx:
            raise ErroCTeDist("Certificado digital A1 e senha são obrigatórios para consultar o Ambiente Nacional do CT-e.")

        ultimo_erro: Exception | None = None
        for tentativa in range(1, 4):
            try:
                with contexto_ssl_mtls(self.caminho_pfx, self.senha_pfx) as ssl_ctx:
                    ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                    ssl_ctx.maximum_version = ssl.TLSVersion.TLSv1_2
                    limits = httpx.Limits(max_keepalive_connections=0, max_connections=4)
                    with httpx.Client(verify=ssl_ctx, http2=False, limits=limits, timeout=self.timeout) as client:
                        resp = client.post(self.url, content=payload, headers=headers)
                        if resp.status_code >= 400:
                            raise ErroCTeDist(f"Erro HTTP {resp.status_code} ao consultar CTeDistribuicaoDFe.")
                        return resp.content
            except (httpx.TransportError, OSError) as exc:
                ultimo_erro = exc
                if tentativa < 3:
                    time.sleep(1.2 * tentativa)
                    continue
                raise ErroCTeDist(f"Falha de conexão com o Ambiente Nacional do CT-e: {exc}") from exc

        raise ErroCTeDist(f"Falha de conexão com o Ambiente Nacional do CT-e: {ultimo_erro}")

    def consultar_dist_nsu(self, *, uf_autor: str, cnpj_ou_cpf: str, ult_nsu: int) -> RespostaDistCTe:
        xml_req = montar_xml_dist_dfe_cte(
            ambiente=self.ambiente,
            uf_autor=uf_autor,
            cnpj_ou_cpf=cnpj_ou_cpf,
            ult_nsu=ult_nsu,
        )
        raw = self._enviar_soap(montar_envelope_soap_cte(xml_req))
        return parsear_resposta_soap_cte(raw)

    def consultar_cons_nsu(self, *, uf_autor: str, cnpj_ou_cpf: str, nsu: int) -> RespostaDistCTe:
        xml_req = montar_xml_dist_dfe_cte(
            ambiente=self.ambiente,
            uf_autor=uf_autor,
            cnpj_ou_cpf=cnpj_ou_cpf,
            cons_nsu=nsu,
        )
        raw = self._enviar_soap(montar_envelope_soap_cte(xml_req))
        return parsear_resposta_soap_cte(raw)
