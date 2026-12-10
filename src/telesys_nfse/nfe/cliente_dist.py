"""Cliente SOAP/XML com mTLS para o Web Service NFeDistribuicaoDFe (NT 2014.002 v1.40)."""

from __future__ import annotations

import base64
import gzip
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from lxml import etree

from telesys_nfse.banco.repositorios.empresa_repo import normalizar_cnpj
from telesys_nfse.certificado.gerenciador import ErroCertificado, contexto_ssl_mtls
from telesys_nfse.config import UFS_IBGE, URLS_NFE_DIST

NS_NFE = "http://www.portalfiscal.inf.br/nfe"
SOAP_ACTION_DIST = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe/nfeDistDFeInteresse"
PARSER_SEGURO = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)

# Mensagens amigáveis para os códigos oficiais da NT 2014.002 v1.40
MENSAGENS_CSTAT_NFE: dict[str, str] = {
    "108": "Serviço do Ambiente Nacional paralisado momentaneamente. Tente novamente mais tarde.",
    "109": "Serviço do Ambiente Nacional paralisado sem previsão.",
    "137": "Nenhum documento localizado no Ambiente Nacional. Aguarde 1 hora antes de consultar novamente.",
    "138": "Documento(s) localizado(s) com sucesso.",
    "214": "Tamanho da mensagem excedeu o limite de 10 KB.",
    "215": "Falha no schema XML da requisição.",
    "217": "NF-e inexistente para a chave de acesso informada.",
    "236": "Chave de acesso com dígito verificador inválido.",
    "252": "Ambiente informado diverge do ambiente do Web Service.",
    "280": "Certificado digital inválido para transmissão.",
    "281": "Certificado digital fora da validade.",
    "283": "Erro na cadeia de certificação do certificado digital.",
    "284": "Certificado digital revogado.",
    "285": "Certificado raiz difere da ICP-Brasil.",
    "286": "Erro no acesso à lista de certificados revogados (LCR).",
    "473": "Certificado digital sem extensão de CNPJ ou CPF.",
    "489": "CNPJ informado inválido.",
    "589": "Número do NSU informado é superior ao maior NSU disponível no Ambiente Nacional.",
    "593": "CNPJ-Base consultado difere do CNPJ-Base do certificado digital.",
    "632": "NF-e fora do prazo de download (máximo 90 dias).",
    "640": "CNPJ não possui permissão para consultar esta NF-e.",
    "641": "NF-e indisponível para o emitente.",
    "653": "NF-e cancelada; arquivo indisponível para download.",
    "654": "NF-e denegada; arquivo indisponível para download.",
    "656": "Consumo indevido (cStat 656). O Ambiente Nacional bloqueou consultas para este CNPJ por 1 hora.",
}


class ErroDistNFe(Exception):
    """Erro na comunicação SOAP ou interpretação do retorno do NFeDistribuicaoDFe."""


@dataclass
class DocZipNFe:
    nsu: int
    schema: str
    conteudo_tipo: str  # RESUMO | COMPLETA | EVENTO | OUTRO
    xml_original: str


@dataclass
class RespostaDistNFe:
    cstat: str
    xmotivo: str
    tp_amb: str
    ver_aplic: str
    dh_resp: str
    ult_nsu: int
    max_nsu: int
    documentos: list[DocZipNFe] = field(default_factory=list)
    xml_bruto: str = ""

    def mensagem_amigavel(self) -> str:
        padrao = MENSAGENS_CSTAT_NFE.get(self.cstat)
        if padrao:
            return f"[{self.cstat}] {padrao}"
        return f"[{self.cstat}] {self.xmotivo or 'Retorno sem descrição.'}"


def classificar_schema_nfe(schema: str) -> str:
    """Classifica o tipo de documento a partir do atributo schema do docZip."""
    s = (schema or "").strip().lower()
    if s.startswith("resnfe"):
        return "RESUMO"
    if s.startswith("procnfe") or s.startswith("nfe_"):
        return "COMPLETA"
    if "evento" in s:
        return "EVENTO"
    return "OUTRO"


def descompactar_doczip(conteudo_b64: str) -> str:
    """Decodifica Base64 e descompacta GZip de um elemento <docZip> preservando UTF-8."""
    if not conteudo_b64 or not conteudo_b64.strip():
        raise ErroDistNFe("Elemento <docZip> recebido sem conteúdo.")
    try:
        bruto = base64.b64decode(conteudo_b64.strip())
        descompactado = gzip.decompress(bruto)
        return descompactado.decode("utf-8")
    except Exception as exc:
        raise ErroDistNFe(f"Falha ao descompactar <docZip> (Base64+GZip): {exc}") from exc


def formatar_nsu_15(nsu: int) -> str:
    """Formata o NSU com 15 dígitos numéricos com zeros à esquerda (tipo TNSU do XSD)."""
    return f"{max(0, int(nsu)):015d}"


def montar_envelope_dist_dfe(
    *,
    ambiente: str,
    cnpj: str,
    c_uf_autor: str | None = None,
    ult_nsu: int | None = None,
    cons_nsu: int | None = None,
    chave_acesso: str | None = None,
) -> bytes:
    """Monta o envelope SOAP 1.1 oficial conforme NT 2014.002 v1.40 (sem prefixo no distDFeInt)."""
    if ambiente not in URLS_NFE_DIST:
        raise ValueError(f"Ambiente NF-e inválido: {ambiente}")

    tp_amb = "1" if ambiente == "producao" else "2"
    cnpj_limpo = normalizar_cnpj(cnpj)
    if len(cnpj_limpo) != 14:
        raise ValueError("CNPJ inválido para consulta NFeDistribuicaoDFe (informe 14 caracteres).")

    tag_uf = ""
    if c_uf_autor:
        uf_cod = str(c_uf_autor).strip()
        if uf_cod not in UFS_IBGE:
            raise ValueError(f"Código de UF IBGE inválido: {uf_cod}")
        tag_uf = f"<cUFAutor>{uf_cod}</cUFAutor>"

    if ult_nsu is not None:
        bloco_consulta = f"<distNSU><ultNSU>{formatar_nsu_15(ult_nsu)}</ultNSU></distNSU>"
    elif cons_nsu is not None:
        bloco_consulta = f"<consNSU><NSU>{formatar_nsu_15(cons_nsu)}</NSU></consNSU>"
    elif chave_acesso is not None:
        ch = "".join(c for c in chave_acesso.strip() if c.isalnum())
        if len(ch) != 44:
            raise ValueError("Chave de acesso da NF-e deve conter exatamente 44 caracteres.")
        bloco_consulta = f"<consChNFe><chNFe>{ch}</chNFe></consChNFe>"
    else:
        raise ValueError("Informe ult_nsu, cons_nsu ou chave_acesso.")

    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<soap:Body>"
        '<nfeDistDFeInteresse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe">'
        '<nfeDadosMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe">'
        '<distDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"{tag_uf}"
        f"<CNPJ>{cnpj_limpo}</CNPJ>"
        f"{bloco_consulta}"
        "</distDFeInt>"
        "</nfeDadosMsg>"
        "</nfeDistDFeInteresse>"
        "</soap:Body>"
        "</soap:Envelope>"
    )
    return xml.encode("utf-8")


def _buscar_local(elem: etree._Element, nome_tag: str) -> etree._Element | None:
    for no in elem.iter():
        if isinstance(no.tag, str) and etree.QName(no).localname == nome_tag:
            return no
    return None


def _texto_filho(elem: etree._Element, nome_tag: str, padrao: str = "") -> str:
    for child in elem:
        if isinstance(child.tag, str) and etree.QName(child).localname == nome_tag:
            return (child.text or "").strip()
    return padrao


def parsear_resposta_dist_dfe(xml_soap: str) -> RespostaDistNFe:
    """Extrai <retDistDFeInt> do envelope SOAP e descompacta todos os <docZip>."""
    try:
        raiz = etree.fromstring(xml_soap.encode("utf-8"), parser=PARSER_SEGURO)
    except etree.XMLSyntaxError as exc:
        raise ErroDistNFe(f"XML SOAP retornado pelo Ambiente Nacional é inválido: {exc}") from exc

    ret = _buscar_local(raiz, "retDistDFeInt")
    if ret is None:
        fault = _buscar_local(raiz, "faultstring")
        if fault is not None and fault.text:
            raise ErroDistNFe(f"Erro SOAP retornado pelo Ambiente Nacional: {fault.text.strip()}")
        raise ErroDistNFe("Elemento <retDistDFeInt> não encontrado na resposta do Ambiente Nacional.")

    cstat = _texto_filho(ret, "cStat")
    xmotivo = _texto_filho(ret, "xMotivo")
    tp_amb = _texto_filho(ret, "tpAmb")
    ver_aplic = _texto_filho(ret, "verAplic")
    dh_resp = _texto_filho(ret, "dhResp")

    ult_nsu_txt = _texto_filho(ret, "ultNSU", "0")
    max_nsu_txt = _texto_filho(ret, "maxNSU", "0")
    try:
        ult_nsu = int(ult_nsu_txt or 0)
    except ValueError:
        ult_nsu = 0
    try:
        max_nsu = int(max_nsu_txt or 0)
    except ValueError:
        max_nsu = 0

    documentos: list[DocZipNFe] = []
    lote = _buscar_local(ret, "loteDistDFeInt")
    if lote is None:
        # NT 2014.002 pág. 18 mostra variante de exemplo; buscamos docZip diretamente dentro de ret
        nos_doc = [n for n in ret.iter() if isinstance(n.tag, str) and etree.QName(n).localname == "docZip"]
    else:
        nos_doc = [n for n in lote if isinstance(n.tag, str) and etree.QName(n).localname == "docZip"]

    for idx, no_doc in enumerate(nos_doc, start=1):
        nsu_attr = (no_doc.get("NSU") or "").strip()
        try:
            nsu_doc = int(nsu_attr) if nsu_attr else idx
        except ValueError:
            nsu_doc = idx
        schema = (no_doc.get("schema") or "").strip()
        xml_desc = descompactar_doczip(no_doc.text or "")
        documentos.append(
            DocZipNFe(
                nsu=nsu_doc,
                schema=schema,
                conteudo_tipo=classificar_schema_nfe(schema),
                xml_original=xml_desc,
            )
        )

    return RespostaDistNFe(
        cstat=cstat,
        xmotivo=xmotivo,
        tp_amb=tp_amb,
        ver_aplic=ver_aplic,
        dh_resp=dh_resp,
        ult_nsu=ult_nsu,
        max_nsu=max_nsu,
        documentos=documentos,
        xml_bruto=xml_soap,
    )


class ClienteDistNFe:
    """Cliente SOAP mTLS para o serviço NFeDistribuicaoDFe do Ambiente Nacional."""

    def __init__(
        self,
        ambiente: str,
        caminho_pfx: Path | None = None,
        senha: str | None = None,
        *,
        http_client: httpx.Client | None = None,
        timeout_segundos: float = 30.0,
    ) -> None:
        if ambiente not in URLS_NFE_DIST:
            raise ValueError(f"Ambiente NF-e inválido: {ambiente}")
        self.ambiente = ambiente
        self.url = URLS_NFE_DIST[ambiente]
        self._caminho_pfx = caminho_pfx
        self._senha = senha
        self._http_client_externo = http_client
        self._http_client: httpx.Client | None = http_client
        self._timeout = timeout_segundos

    def __enter__(self) -> ClienteDistNFe:
        if self._http_client_externo is not None:
            self._http_client = self._http_client_externo
            return self

        if not self._caminho_pfx or not self._senha:
            raise ErroDistNFe("Certificado digital e senha são obrigatórios para consultar a NF-e.")

        try:
            with contexto_ssl_mtls(self._caminho_pfx, self._senha) as ssl_ctx:
                self._http_client = httpx.Client(
                    verify=ssl_ctx,
                    timeout=self._timeout,
                    http2=False,
                    limits=httpx.Limits(max_keepalive_connections=0),
                    headers={"Connection": "close"},
                )
        except ErroCertificado as exc:
            raise ErroDistNFe(str(exc)) from exc
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._http_client is not None and self._http_client_externo is None:
            self._http_client.close()
            self._http_client = None

    def _enviar_soap(self, payload: bytes) -> RespostaDistNFe:
        if self._http_client is None:
            raise ErroDistNFe("ClienteDistNFe precisa ser usado dentro de um bloco 'with'.")

        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": f'"{SOAP_ACTION_DIST}"',
        }

        resp = None
        ultimo_erro: Exception | None = None
        for tentativa in range(3):
            try:
                resp = self._http_client.post(self.url, content=payload, headers=headers)
                break
            except ssl.SSLError as exc:
                raise ErroDistNFe(f"Falha TLS/mTLS ao comunicar com o Ambiente Nacional da NF-e: {exc}") from exc
            except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                ultimo_erro = exc
                if tentativa < 2:
                    time.sleep(1.0 * (tentativa + 1))
                    continue
                raise ErroDistNFe(
                    f"Conexão interrompida pelo Ambiente Nacional após 3 tentativas: {exc}"
                ) from exc
            except httpx.TimeoutException as exc:
                raise ErroDistNFe("Tempo esgotado aguardando resposta do Ambiente Nacional da NF-e.") from exc
            except httpx.HTTPError as exc:
                raise ErroDistNFe(f"Erro HTTP ao consultar o Ambiente Nacional da NF-e: {exc}") from exc

        if resp is None:
            raise ErroDistNFe(f"Falha ao obter resposta do Ambiente Nacional: {ultimo_erro}")

        if resp.status_code in (401, 403):
            raise ErroDistNFe(
                f"Certificado digital recusado pelo Ambiente Nacional (HTTP {resp.status_code})."
            )

        if resp.status_code != 200:
            raise ErroDistNFe(
                f"O Ambiente Nacional respondeu com HTTP {resp.status_code} ao NFeDistribuicaoDFe."
            )

        return parsear_resposta_dist_dfe(resp.text)

    def consultar_dist_nsu(
        self,
        *,
        cnpj: str,
        ult_nsu: int,
        c_uf_autor: str | None = None,
    ) -> RespostaDistNFe:
        payload = montar_envelope_dist_dfe(
            ambiente=self.ambiente,
            cnpj=cnpj,
            c_uf_autor=c_uf_autor,
            ult_nsu=ult_nsu,
        )
        return self._enviar_soap(payload)

    def consultar_cons_nsu(
        self,
        *,
        cnpj: str,
        nsu: int,
        c_uf_autor: str | None = None,
    ) -> RespostaDistNFe:
        payload = montar_envelope_dist_dfe(
            ambiente=self.ambiente,
            cnpj=cnpj,
            c_uf_autor=c_uf_autor,
            cons_nsu=nsu,
        )
        return self._enviar_soap(payload)

    def consultar_chave(
        self,
        *,
        cnpj: str,
        chave_acesso: str,
        c_uf_autor: str | None = None,
    ) -> RespostaDistNFe:
        payload = montar_envelope_dist_dfe(
            ambiente=self.ambiente,
            cnpj=cnpj,
            c_uf_autor=c_uf_autor,
            chave_acesso=chave_acesso,
        )
        return self._enviar_soap(payload)
