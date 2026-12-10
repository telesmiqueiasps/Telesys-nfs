"""Hash e verificação segura de senhas com PBKDF2-HMAC-SHA256."""

from __future__ import annotations

import hashlib
import hmac
import secrets

ALGORITMO = "pbkdf2_sha256"
ITERACOES = 260_000


def gerar_hash_senha(senha: str) -> str:
    """Gera hash seguro com salt aleatório de 16 bytes."""
    if not senha:
        raise ValueError("A senha não pode estar vazia.")
    salt = secrets.token_bytes(16)
    derivado = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, ITERACOES)
    return f"{ALGORITMO}${ITERACOES}${salt.hex()}${derivado.hex()}"


def verificar_senha(senha: str, senha_hash: str) -> bool:
    """Compara senha em tempo constante contra o hash armazenado."""
    if not senha or not senha_hash:
        return False
    try:
        alg, iter_str, salt_hex, hash_hex = senha_hash.split("$", 3)
        if alg != ALGORITMO:
            return False
        iteracoes = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        esperado = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False

    calculado = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, iteracoes)
    return hmac.compare_digest(calculado, esperado)
