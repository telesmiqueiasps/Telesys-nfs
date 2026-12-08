"""Leitura, validação de certificado A1 (.pfx) e criação de contexto SSL para mTLS."""

from __future__ import annotations

import os
import re
import secrets
import ssl
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtensionOID, NameOID, ObjectIdentifier

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.config import DIAS_ALERTA_CERTIFICADO, URLS_ADN

# OID padrão ICP-Brasil para CNPJ da pessoa jurídica no SubjectAlternativeName
OID_ICP_BRASIL_CNPJ = ObjectIdentifier("2.16.76.1.3.3")
REGEX_CNPJ_CN = re.compile(r":([A-Za-z0-9]{12}[0-9]{2})\b")
REGEX_CNPJ_PURO = re.compile(r"([A-Za-z0-9]{12}[0-9]{2})")


class ErroCertificado(Exception):
    """Erro de leitura ou validação do certificado digital A1."""


@dataclass
class InfoCertificado:
    """Metadados extraídos de um certificado digital A1."""

    titular: str
    cnpj: str | None
    cnpj_formatado: str | None
    raiz_cnpj: str | None
    emissor: str
    numero_serie: str
    valido_de: str
    valido_ate: str
    dias_para_vencer: int
    vencido: bool
    alerta_vencimento: bool

    def para_dict(self) -> dict:
        return asdict(self)


def _extrair_texto_asn1(valor_bytes: bytes) -> str:
    """Decodifica string simples encapsulada em DER (OctetString/UTF8String/PrintableString)."""
    # Remove cabeçalho DER simples (tag + length) se presente
    if len(valor_bytes) >= 2 and valor_bytes[0] in (0x04, 0x0C, 0x13, 0x16):
        tamanho = valor_bytes[1]
        if tamanho < 0x80 and len(valor_bytes) >= 2 + tamanho:
            valor_bytes = valor_bytes[2 : 2 + tamanho]
    return valor_bytes.decode("utf-8", errors="ignore").strip()


def _extrair_cnpj_certificado(cert: x509.Certificate) -> str | None:
    """Tenta extrair o CNPJ do certificado (OID ICP-Brasil 2.16.76.1.3.3 ou CN)."""
    # 1. SubjectAlternativeName -> OtherName (ICP-Brasil CNPJ)
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        for nome in san.get_values_for_type(x509.OtherName):
            if nome.type_id == OID_ICP_BRASIL_CNPJ:
                texto = _extrair_texto_asn1(nome.value)
                match = REGEX_CNPJ_PURO.search(normalizar_cnpj(texto))
                if match:
                    return match.group(1)
    except x509.ExtensionNotFound:
        pass

    # 2. Fallback: Subject CN no padrão "RAZAO SOCIAL:12345678000199"
    cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if cns:
        cn_valor = str(cns[0].value)
        match = REGEX_CNPJ_CN.search(cn_valor)
        if match:
            return normalizar_cnpj(match.group(1))

    return None


def _obter_nome_legivel(nome: x509.Name) -> str:
    """Extrai o Common Name (ou Organization Name) de um objeto x509.Name."""
    for oid in (NameOID.COMMON_NAME, NameOID.ORGANIZATION_NAME):
        attrs = nome.get_attributes_for_oid(oid)
        if attrs:
            return str(attrs[0].value).strip()
    return nome.rfc4514_string()


def _limpar_titular(cn: str, cnpj: str | None) -> str:
    """Remove o sufixo ':CNPJ' do Common Name para exibição limpa do titular."""
    if cnpj and cn.upper().endswith(f":{cnpj.upper()}"):
        return cn[: -(len(cnpj) + 1)].strip()
    return cn


def carregar_e_validar_pfx(conteudo_pfx: bytes, senha: str) -> InfoCertificado:
    """Abre um certificado PKCS#12 (.pfx) em memória e extrai metadados e status de validade."""
    if not conteudo_pfx:
        raise ErroCertificado("O arquivo do certificado está vazio.")
    if not senha:
        raise ErroCertificado("Informe a senha do certificado digital.")

    try:
        chave_privada, cert, _cadeia = pkcs12.load_key_and_certificates(
            conteudo_pfx,
            senha.encode("utf-8"),
        )
    except ValueError as exc:
        raise ErroCertificado(
            "Não foi possível abrir o certificado. Verifique se a senha está correta e se o arquivo é um .pfx/.p12 válido."
        ) from exc
    except Exception as exc:
        raise ErroCertificado(f"Falha ao ler o arquivo do certificado: {exc}") from exc

    if cert is None or chave_privada is None:
        raise ErroCertificado("O arquivo .pfx não contém certificado e chave privada válidos.")

    agora = datetime.now(timezone.utc)
    valido_de = cert.not_valid_before_utc
    valido_ate = cert.not_valid_after_utc
    delta = valido_ate - agora
    dias_para_vencer = delta.days
    vencido = agora > valido_ate
    alerta_vencimento = vencido or (dias_para_vencer <= DIAS_ALERTA_CERTIFICADO)

    cnpj = _extrair_cnpj_certificado(cert)
    cn_bruto = _obter_nome_legivel(cert.subject)
    titular = _limpar_titular(cn_bruto, cnpj)
    emissor = _obter_nome_legivel(cert.issuer)
    numero_serie = format(cert.serial_number, "X")

    return InfoCertificado(
        titular=titular,
        cnpj=cnpj,
        cnpj_formatado=formatar_cnpj(cnpj) if cnpj else None,
        raiz_cnpj=cnpj[:8] if cnpj else None,
        emissor=emissor,
        numero_serie=numero_serie,
        valido_de=valido_de.isoformat(),
        valido_ate=valido_ate.isoformat(),
        dias_para_vencer=dias_para_vencer,
        vencido=vencido,
        alerta_vencimento=alerta_vencimento,
    )


def _apagar_arquivo_seguro(caminho: Path) -> None:
    """Sobrescreve e remove o arquivo temporário do disco."""
    try:
        if caminho.exists():
            tamanho = caminho.stat().st_size
            with open(caminho, "r+b") as arq:
                arq.write(b"\x00" * tamanho)
                arq.flush()
            caminho.unlink(missing_ok=True)
    except OSError:
        caminho.unlink(missing_ok=True)


@contextmanager
def contexto_ssl_mtls(caminho_pfx: Path, senha: str) -> Iterator[ssl.SSLContext]:
    """Cria um SSLContext configurado com mTLS usando PEM temporário criptografado.

    O arquivo temporário tem a chave privada criptografada com senha efêmera aleatória
    e é sobrescrito e excluído imediatamente após o carregamento em memória.
    """
    if not caminho_pfx.exists():
        raise ErroCertificado("Arquivo do certificado (.pfx) não encontrado.")

    conteudo = caminho_pfx.read_bytes()
    try:
        chave_privada, cert, cadeia = pkcs12.load_key_and_certificates(
            conteudo,
            senha.encode("utf-8"),
        )
    except ValueError as exc:
        raise ErroCertificado("Senha do certificado inválida ou arquivo .pfx corrompido.") from exc

    if cert is None or chave_privada is None:
        raise ErroCertificado("O certificado .pfx não possui chave privada.")

    senha_efemera = secrets.token_bytes(32)
    pem_chave_criptografada = chave_privada.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(senha_efemera),
    )
    pem_cert = cert.public_bytes(serialization.Encoding.PEM)
    pem_cadeia = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in (cadeia or []))

    fd, nome_tmp = tempfile.mkstemp(prefix="telesys_mtls_", suffix=".pem")
    caminho_tmp = Path(nome_tmp)
    try:
        with os.fdopen(fd, "wb") as arq:
            arq.write(pem_cert)
            arq.write(pem_cadeia)
            arq.write(pem_chave_criptografada)
            arq.flush()

        ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
        # Força TLS 1.2 para compatibilidade com mTLS dos gateways SERPRO/ADN
        # (evita WinError 10054 por renegociação pós-handshake do TLS 1.3)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(caminho_tmp), password=senha_efemera)
    finally:
        # Remove imediatamente do disco; o OpenSSL já carregou a cadeia em memória
        _apagar_arquivo_seguro(caminho_tmp)

    yield ctx


def testar_conexao_adn(
    caminho_pfx: Path,
    senha: str,
    ambiente: str,
    cnpj_consulta: str | None = None,
) -> dict:
    """Executa um teste real de handshake mTLS contra o ADN no ambiente informado."""
    if ambiente not in URLS_ADN:
        raise ValueError(f"Ambiente inválido: {ambiente}")

    info = carregar_e_validar_pfx(caminho_pfx.read_bytes(), senha)
    if info.vencido:
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": None,
            "mensagem": "O certificado digital está vencido. Carregue um certificado válido antes de conectar ao ADN.",
        }

    cnpj = normalizar_cnpj(cnpj_consulta or info.cnpj or "")
    url_base = URLS_ADN[ambiente]
    if cnpj:
        url_teste = f"{url_base}/DFe/0?cnpjConsulta={cnpj}&lote=true"
    else:
        url_teste = f"{url_base}/DFe/0?lote=true"

    try:
        with contexto_ssl_mtls(caminho_pfx, senha) as ssl_ctx:
            with httpx.Client(
                verify=ssl_ctx,
                timeout=20.0,
                http2=False,
                headers={"Accept": "application/json", "Connection": "close"},
            ) as client:
                resp = client.get(url_teste)

        status = resp.status_code
        if status == 200:
            return {
                "sucesso": True,
                "ambiente": ambiente,
                "http_status": status,
                "mensagem": "Conexão mTLS com o ADN estabelecida com sucesso (documentos disponíveis).",
            }
        if status == 404:
            return {
                "sucesso": True,
                "ambiente": ambiente,
                "http_status": status,
                "mensagem": "Conexão mTLS com o ADN estabelecida com sucesso (nenhum documento pendente para o NSU 0).",
            }
        if status == 400:
            return {
                "sucesso": True,
                "ambiente": ambiente,
                "http_status": status,
                "mensagem": "Conexão mTLS aceita pelo ADN, porém a consulta retornou HTTP 400 (verifique se o CNPJ está habilitado no ambiente escolhido).",
            }
        if status in (401, 403):
            return {
                "sucesso": False,
                "ambiente": ambiente,
                "http_status": status,
                "mensagem": f"O ADN recusou a autenticação do certificado (HTTP {status}). Verifique se o certificado ICP-Brasil é válido e autorizado para este CNPJ.",
            }
        if status == 429:
            return {
                "sucesso": True,
                "ambiente": ambiente,
                "http_status": status,
                "mensagem": "Conexão mTLS aceita pelo ADN, mas o limite de requisições foi atingido (HTTP 429). Aguarde antes de consultar novamente.",
            }
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": status,
            "mensagem": f"O ADN respondeu com status inesperado (HTTP {status}).",
        }
    except ssl.SSLError as exc:
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": None,
            "mensagem": f"Falha no handshake TLS/mTLS com o ADN: {exc}",
        }
    except httpx.TimeoutException:
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": None,
            "mensagem": "Tempo esgotado ao conectar ao ADN. Verifique sua conexão com a internet ou instabilidade do portal.",
        }
    except httpx.ConnectError as exc:
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": None,
            "mensagem": f"Não foi possível conectar ao servidor do ADN: {exc}",
        }
    except ErroCertificado as exc:
        return {
            "sucesso": False,
            "ambiente": ambiente,
            "http_status": None,
            "mensagem": str(exc),
        }
