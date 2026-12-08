"""Dependências compartilhadas da API (autenticação por token de sessão)."""

from __future__ import annotations

import secrets
from fastapi import Header, HTTPException, Request, status


def verificar_token_sessao(
    request: Request,
    x_telesys_token: str | None = Header(default=None, alias="X-Telesys-Token"),
) -> None:
    """Valida o token de sessão em todas as rotas da API local."""
    token_esperado: str = request.app.state.token_sessao
    if not x_telesys_token or not secrets.compare_digest(x_telesys_token, token_esperado):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão inválida ou não autorizada.",
        )
