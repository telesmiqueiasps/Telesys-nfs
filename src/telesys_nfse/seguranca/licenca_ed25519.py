"""Assinatura e verificação assimétrica Ed25519 para licenças online (anti-fraude / anti-hosts)."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

PREFIXO_TOKEN = "TSL1"


class ErroLicencaAssinada(Exception):
    """Lançada quando o token de licença Ed25519 é inválido, expirado ou de outra máquina."""


def _b64u_enc(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")


def _b64u_dec(txt: str) -> bytes:
    pad = "=" * ((4 - len(txt) % 4) % 4)
    return base64.urlsafe_b64decode(txt + pad)


def gerar_par_chaves_ed25519() -> tuple[str, str]:
    """Gera um par (chave_privada_b64, chave_publica_b64) em formato raw 32 bytes Base64."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(priv_raw).decode("ascii"), base64.b64encode(pub_raw).decode("ascii")


def assinar_token_licenca(payload: dict[str, Any], chave_privada_b64: str) -> str:
    """Assina um payload JSON de licença no formato TSL1.<payload_b64url>.<sig_b64url>."""
    priv_bytes = base64.b64decode(chave_privada_b64.strip())
    priv = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    payload_b64 = _b64u_enc(payload_bytes)
    assinatura = priv.sign(f"{PREFIXO_TOKEN}.{payload_b64}".encode("ascii"))
    return f"{PREFIXO_TOKEN}.{payload_b64}.{_b64u_enc(assinatura)}"


def verificar_token_licenca(
    token: str,
    chave_publica_b64: str,
    *,
    id_esperado: str,
    machine_id_esperado: str,
    agora_utc: datetime | None = None,
) -> dict[str, Any]:
    """Verifica assinatura Ed25519, status='ok', ID do cliente, Machine ID e data de expiração."""
    if not token or not chave_publica_b64:
        raise ErroLicencaAssinada("Token de licença ou chave pública Ed25519 ausentes.")

    partes = token.strip().split(".")
    if len(partes) != 3 or partes[0] != PREFIXO_TOKEN:
        raise ErroLicencaAssinada("Formato de token de licença inválido.")

    _, payload_b64, sig_b64 = partes
    try:
        pub_bytes = base64.b64decode(chave_publica_b64.strip())
        pub = Ed25519PublicKey.from_public_bytes(pub_bytes)
        assinatura = _b64u_dec(sig_b64)
        pub.verify(assinatura, f"{PREFIXO_TOKEN}.{payload_b64}".encode("ascii"))
    except (InvalidSignature, ValueError) as exc:
        raise ErroLicencaAssinada("Assinatura digital Ed25519 inválida. Possível tentativa de falsificação.") from exc

    try:
        payload = json.loads(_b64u_dec(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ErroLicencaAssinada("Payload de licença corrompido.") from exc

    if str(payload.get("status") or "").strip().lower() != "ok":
        raise ErroLicencaAssinada(str(payload.get("mensagem") or "Licença bloqueada pelo desenvolvedor."))

    id_tok = str(payload.get("id") or "").strip().upper()
    if id_esperado and id_tok != id_esperado.strip().upper():
        raise ErroLicencaAssinada("Token de licença não pertence a este ID validador.")

    hw_tok = str(payload.get("machine_id") or "").strip().upper()
    if hw_tok and hw_tok != "*" and hw_tok != machine_id_esperado.strip().upper():
        raise ErroLicencaAssinada("Esta licença está vinculada a outro computador (Hardware ID divergente).")

    exp_ts = payload.get("exp")
    if exp_ts is not None:
        agora = agora_utc or datetime.now(timezone.utc)
        if agora.timestamp() > float(exp_ts):
            raise ErroLicencaAssinada("Token de licença expirado. Conecte-se à internet para revalidar.")

    return payload
