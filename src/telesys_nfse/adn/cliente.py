"""Cliente HTTP mTLS para a API ADN Contribuintes conforme adn-contribuinte.openapi.json."""

from __future__ import annotations

import base64
import gzip
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx

from telesys_nfse.certificado.gerenciador import ErroCertificado, contexto_ssl_mtls
from telesys_nfse.config import URLS_ADN


class ErroADN(Exception):
    """Erro na comunicação ou interpretação de resposta do ADN."""


class ErroLimiteRequisicoes(ErroADN):
    """Erro disparado quando o ADN retorna HTTP 429 (Too Many Requests)."""

    def __init__(self, retry_after_segundos: float, mensagem: str = "") -> None:
        self.retry_after_segundos = max(1.0, float(retry_after_segundos))
        super().__init__(
            mensagem or f"Limite de requisições atingido no ADN (HTTP 429). Aguardar {self.retry_after_segundos:.0f}s."
        )


@dataclass
class MensagemADN:
    codigo: str | None = None
    descricao: str | None = None
    complemento: str | None = None
    parametros: list[str] = field(default_factory=list)

    def formatar(self) -> str:
        partes = []
        if self.codigo:
            partes.append(f"[{self.codigo}]")
        if self.descricao:
            partes.append(self.descricao)
        if self.complemento:
            partes.append(f"({self.complemento})")
        return " ".join(partes) if partes else "Mensagem sem descrição"


@dataclass
class ItemDFeADN:
    nsu: int
    chave_acesso: str | None
    tipo_documento: str
    tipo_evento: str | None
    arquivo_xml_b64: str | None
    data_hora_geracao: str | None


@dataclass
class RespostaLoteADN:
    http_status: int
    status_processamento: str
    lote_dfe: list[ItemDFeADN] = field(default_factory=list)
    alertas: list[MensagemADN] = field(default_factory=list)
    erros: list[MensagemADN] = field(default_factory=list)
    tipo_ambiente: str | None = None
    versao_aplicativo: str | None = None
    data_hora_processamento: str | None = None

    def resumo_erros(self) -> str:
        if not self.erros:
            return f"Rejeição do ADN (HTTP {self.http_status})."
        return "; ".join(e.formatar() for e in self.erros)


def descompactar_xml_adn(arquivo_xml_b64: str) -> str:
    """Decodifica Base64 e descompacta GZip de um ArquivoXml retornado pelo ADN."""
    if not arquivo_xml_b64:
        raise ErroADN("Documento retornado pelo ADN sem conteúdo em ArquivoXml.")
    try:
        comprimido = base64.b64decode(arquivo_xml_b64)
        xml_bytes = gzip.decompress(comprimido)
        return xml_bytes.decode("utf-8")
    except Exception as exc:
        raise ErroADN(f"Falha ao decodificar/descompactar ArquivoXml (Base64+GZip): {exc}") from exc


def interpretar_retry_after(valor_header: str | None, padrao_segundos: float = 5.0) -> float:
    """Interpreta o cabeçalho HTTP Retry-After (segundos inteiros ou data HTTP)."""
    if not valor_header:
        return padrao_segundos
    texto = valor_header.strip()
    try:
        return max(1.0, float(int(texto)))
    except ValueError:
        pass
    try:
        dt_alvo = parsedate_to_datetime(texto)
        if dt_alvo.tzinfo is None:
            dt_alvo = dt_alvo.replace(tzinfo=timezone.utc)
        delta = (dt_alvo - datetime.now(timezone.utc)).total_seconds()
        return max(1.0, delta)
    except Exception:
        return padrao_segundos


def _parsear_mensagens(lista: Any) -> list[MensagemADN]:
    if not isinstance(lista, list):
        return []
    resultado: list[MensagemADN] = []
    for item in lista:
        if not isinstance(item, dict):
            continue
        resultado.append(
            MensagemADN(
                codigo=item.get("Codigo") or item.get("codigo"),
                descricao=item.get("Descricao") or item.get("descricao"),
                complemento=item.get("Complemento") or item.get("complemento"),
                parametros=list(item.get("Parametros") or item.get("parametros") or []),
            )
        )
    return resultado


def _parsear_resposta_lote(http_status: int, dados: dict[str, Any]) -> RespostaLoteADN:
    status_proc = str(
        dados.get("StatusProcessamento") or dados.get("statusProcessamento") or ""
    ).strip()

    lote_bruto = dados.get("LoteDFe") or dados.get("loteDFe") or []
    itens: list[ItemDFeADN] = []
    if isinstance(lote_bruto, list):
        for item in lote_bruto:
            if not isinstance(item, dict):
                continue
            nsu_val = item.get("NSU") if "NSU" in item else item.get("nsu")
            if nsu_val is None:
                continue
            itens.append(
                ItemDFeADN(
                    nsu=int(nsu_val),
                    chave_acesso=item.get("ChaveAcesso") or item.get("chaveAcesso"),
                    tipo_documento=str(
                        item.get("TipoDocumento") or item.get("tipoDocumento") or "NENHUM"
                    ),
                    tipo_evento=item.get("TipoEvento") or item.get("tipoEvento"),
                    arquivo_xml_b64=item.get("ArquivoXml") or item.get("arquivoXml"),
                    data_hora_geracao=item.get("DataHoraGeracao") or item.get("dataHoraGeracao"),
                )
            )

    return RespostaLoteADN(
        http_status=http_status,
        status_processamento=status_proc,
        lote_dfe=itens,
        alertas=_parsear_mensagens(dados.get("Alertas") or dados.get("alertas")),
        erros=_parsear_mensagens(dados.get("Erros") or dados.get("erros")),
        tipo_ambiente=dados.get("TipoAmbiente") or dados.get("tipoAmbiente"),
        versao_aplicativo=dados.get("VersaoAplicativo") or dados.get("versaoAplicativo"),
        data_hora_processamento=dados.get("DataHoraProcessamento")
        or dados.get("dataHoraProcessamento"),
    )


class ClienteADN:
    """Cliente HTTP síncrono com mTLS para consulta de DF-e por NSU no ADN."""

    def __init__(
        self,
        ambiente: str,
        caminho_pfx: Path | None = None,
        senha: str | None = None,
        *,
        http_client: httpx.Client | None = None,
        timeout_segundos: float = 30.0,
    ) -> None:
        if ambiente not in URLS_ADN:
            raise ValueError(f"Ambiente ADN inválido: {ambiente}")
        self.ambiente = ambiente
        self.url_base = URLS_ADN[ambiente]
        self._caminho_pfx = caminho_pfx
        self._senha = senha
        self._http_client_externo = http_client
        self._http_client: httpx.Client | None = http_client
        self._timeout = timeout_segundos

    def __enter__(self) -> ClienteADN:
        if self._http_client_externo is not None:
            self._http_client = self._http_client_externo
            return self

        if not self._caminho_pfx or not self._senha:
            raise ErroADN("Certificado digital e senha são obrigatórios para conectar ao ADN.")

        try:
            with contexto_ssl_mtls(self._caminho_pfx, self._senha) as ssl_ctx:
                self._http_client = httpx.Client(
                    verify=ssl_ctx,
                    timeout=self._timeout,
                    http2=False,
                    limits=httpx.Limits(max_keepalive_connections=0),
                    headers={"Accept": "application/json", "Connection": "close"},
                )
        except ErroCertificado as exc:
            raise ErroADN(str(exc)) from exc
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._http_client is not None and self._http_client_externo is None:
            self._http_client.close()
            self._http_client = None

    def _executar_get(self, url: str, params: dict[str, Any] | None = None) -> RespostaLoteADN:
        if self._http_client is None:
            raise ErroADN("ClienteADN precisa ser usado dentro de um bloco 'with'.")

        resp = None
        ultimo_erro: Exception | None = None
        for tentativa in range(3):
            try:
                resp = self._http_client.get(url, params=params)
                break
            except ssl.SSLError as exc:
                raise ErroADN(f"Falha TLS/mTLS ao comunicar com o ADN: {exc}") from exc
            except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                ultimo_erro = exc
                if tentativa < 2:
                    time.sleep(1.0 * (tentativa + 1))
                    continue
                raise ErroADN(
                    f"Conexão interrompida pelo servidor do ADN após 3 tentativas: {exc}"
                ) from exc
            except httpx.TimeoutException as exc:
                raise ErroADN("Tempo esgotado aguardando resposta do ADN.") from exc
            except httpx.HTTPError as exc:
                raise ErroADN(f"Erro HTTP ao consultar o ADN: {exc}") from exc

        if resp is None:
            raise ErroADN(f"Falha ao obter resposta do ADN: {ultimo_erro}")

        if resp.status_code == 429:
            espera = interpretar_retry_after(resp.headers.get("Retry-After"))
            raise ErroLimiteRequisicoes(espera)

        if resp.status_code in (401, 403):
            raise ErroADN(
                f"Autenticação mTLS recusada pelo ADN (HTTP {resp.status_code}). "
                "Verifique a validade e a autorização do certificado digital."
            )

        if resp.status_code in (200, 400, 404):
            try:
                dados = resp.json()
            except ValueError as exc:
                if resp.status_code == 404:
                    # Caso extremo: 404 sem corpo JSON é tratado como fim de fila defensivo
                    return RespostaLoteADN(
                        http_status=404,
                        status_processamento="NENHUM_DOCUMENTO_LOCALIZADO",
                    )
                raise ErroADN(
                    f"O ADN retornou HTTP {resp.status_code} com corpo inválido (não JSON)."
                ) from exc

            if not isinstance(dados, dict):
                raise ErroADN(f"Resposta inesperada do ADN (HTTP {resp.status_code}).")
            return _parsear_resposta_lote(resp.status_code, dados)

        raise ErroADN(f"O ADN respondeu com status HTTP inesperado: {resp.status_code}.")

    def consultar_dfe_por_nsu(
        self,
        ultimo_nsu: int,
        cnpj_consulta: str | None = None,
        lote: bool = True,
    ) -> RespostaLoteADN:
        """Consulta GET /contribuintes/DFe/{NSU}?cnpjConsulta=...&lote=true."""
        params: dict[str, Any] = {"lote": "true" if lote else "false"}
        if cnpj_consulta:
            params["cnpjConsulta"] = cnpj_consulta
        url = f"{self.url_base}/DFe/{int(ultimo_nsu)}"
        return self._executar_get(url, params=params)

    def consultar_eventos_chave(self, chave_acesso: str) -> RespostaLoteADN:
        """Consulta GET /contribuintes/NFSe/{ChaveAcesso}/Eventos."""
        url = f"{self.url_base}/NFSe/{chave_acesso}/Eventos"
        return self._executar_get(url)
