"""Criptografia AES-256-GCM para XMLs em repouso e selo HMAC-SHA256 anti-adulteração do SQLite."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from functools import lru_cache

import keyring
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from telesys_nfse.config import SERVICO_KEYRING
from telesys_nfse.seguranca.hardware import obter_machine_id

CONTA_CHAVE_MESTRA = "chave_mestra_seguranca_v1"
PREFIXO_XML_CIFRADO = "ENC1:"


class ErroIntegridadeBanco(Exception):
    """Lançada quando uma adulteração externa no banco SQLite é detectada."""


def _derivar_subchave(chave_mestra: bytes, contexto: str) -> bytes:
    """Deriva subchave determinística de 32 bytes vinculada ao contexto e à máquina."""
    return hmac.new(chave_mestra, contexto.encode("utf-8"), hashlib.sha256).digest()


def obter_ou_criar_chave_mestra() -> bytes:
    """Obtém (ou gera na primeira execução) a chave mestra de 256 bits no Cofre do Windows (DPAPI).

    Em testes automatizados, TELESYS_CHAVE_MESTRA_HEX evita tocar no Cofre real do usuário.
    """
    env_hex = os.environ.get("TELESYS_CHAVE_MESTRA_HEX", "").strip()
    if env_hex:
        return bytes.fromhex(env_hex)

    return _obter_ou_criar_chave_mestra_keyring()


@lru_cache(maxsize=1)
def _obter_ou_criar_chave_mestra_keyring() -> bytes:
    try:
        salva = keyring.get_password(SERVICO_KEYRING, CONTA_CHAVE_MESTRA)
        if salva:
            return bytes.fromhex(salva.strip())
        nova = secrets.token_bytes(32)
        keyring.set_password(SERVICO_KEYRING, CONTA_CHAVE_MESTRA, nova.hex())
        return nova
    except Exception:
        # Fallback determinístico vinculado ao Hardware ID caso keyring não esteja disponível (ex.: sandbox)
        hw = obter_machine_id()
        return hashlib.sha256(f"TELESYS-FALLBACK-KEY|{hw}".encode("utf-8")).digest()


def limpar_cache_chave_mestra() -> None:
    _obter_ou_criar_chave_mestra_keyring.cache_clear()


# ── Criptografia AES-256-GCM para XMLs em repouso ────────────────────────────


def eh_xml_cifrado(texto: str | None) -> bool:
    return bool(texto) and str(texto).startswith(PREFIXO_XML_CIFRADO)


def cifrar_xml(xml_original: str, chave_mestra: bytes | None = None) -> str:
    """Criptografa um XML UTF-8 com AES-256-GCM (nonce aleatório de 96 bits por registro)."""
    if not xml_original:
        return ""
    if eh_xml_cifrado(xml_original):
        return xml_original
    cm = chave_mestra or obter_ou_criar_chave_mestra()
    chave_xml = _derivar_subchave(cm, "telesys-xml-aes256-gcm-v1")
    nonce = secrets.token_bytes(12)
    aes = AESGCM(chave_xml)
    cifrado = aes.encrypt(nonce, xml_original.encode("utf-8"), b"telesys-xml-v1")
    b64 = base64.b64encode(nonce + cifrado).decode("ascii")
    return f"{PREFIXO_XML_CIFRADO}{b64}"


def decifrar_xml(texto_armazenado: str | None, chave_mestra: bytes | None = None) -> str:
    """Decifra um XML cifrado (ENC1:...) ou retorna texto claro legado sem quebrar retrocompatibilidade."""
    if not texto_armazenado:
        return ""
    if not eh_xml_cifrado(texto_armazenado):
        return texto_armazenado
    cm = chave_mestra or obter_ou_criar_chave_mestra()
    chave_xml = _derivar_subchave(cm, "telesys-xml-aes256-gcm-v1")
    try:
        bruto = base64.b64decode(texto_armazenado[len(PREFIXO_XML_CIFRADO) :])
        nonce, dados = bruto[:12], bruto[12:]
        aes = AESGCM(chave_xml)
        plano = aes.decrypt(nonce, dados, b"telesys-xml-v1")
        return plano.decode("utf-8")
    except Exception as exc:
        raise ErroIntegridadeBanco(
            "Não foi possível decifrar um XML do banco local. O arquivo pode ter sido copiado de outra máquina ou adulterado."
        ) from exc


# ── Selo HMAC-SHA256 anti-adulteração de registros críticos ──────────────────


def _hmac_texto(payload: str, contexto: str, chave_mestra: bytes | None = None) -> str:
    cm = chave_mestra or obter_ou_criar_chave_mestra()
    chave = _derivar_subchave(cm, contexto)
    return hmac.new(chave, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def selar_usuario(
    *,
    usuario: str,
    nome: str,
    senha_hash: str,
    is_admin: bool | int,
    ativo: bool | int,
    permissoes_json: str,
    chave_mestra: bytes | None = None,
) -> str:
    """Gera selo HMAC-SHA256 para uma linha da tabela usuarios."""
    canonical = "|".join(
        [
            str(usuario).strip().lower(),
            str(nome).strip(),
            str(senha_hash),
            "1" if bool(is_admin) else "0",
            "1" if bool(ativo) else "0",
            str(permissoes_json or "{}"),
        ]
    )
    return _hmac_texto(canonical, "telesys-hmac-usuario-v1", chave_mestra)


def verificar_selo_usuario(
    *,
    selo_salvo: str | None,
    usuario: str,
    nome: str,
    senha_hash: str,
    is_admin: bool | int,
    ativo: bool | int,
    permissoes_json: str,
    chave_mestra: bytes | None = None,
) -> bool:
    if not selo_salvo:
        return False
    esperado = selar_usuario(
        usuario=usuario,
        nome=nome,
        senha_hash=senha_hash,
        is_admin=is_admin,
        ativo=ativo,
        permissoes_json=permissoes_json,
        chave_mestra=chave_mestra,
    )
    return hmac.compare_digest(str(selo_salvo), esperado)


CHAVES_CONFIG_CRITICAS = frozenset(
    {
        "id_validador",
        "licenca_token_assinado",
        "exigir_assinatura_ed25519",
        "ed25519_chave_publica",
        "url_validador_assinado",
    }
)


def selar_config_critica(chave: str, valor: str, chave_mestra: bytes | None = None) -> str:
    canonical = f"{chave.strip()}|{valor}"
    return _hmac_texto(canonical, "telesys-hmac-config-v1", chave_mestra)


def verificar_selo_config_critica(
    *,
    selo_salvo: str | None,
    chave: str,
    valor: str,
    chave_mestra: bytes | None = None,
) -> bool:
    if not selo_salvo:
        return False
    esperado = selar_config_critica(chave, valor, chave_mestra)
    return hmac.compare_digest(str(selo_salvo), esperado)
