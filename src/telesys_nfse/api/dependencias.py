"""Dependências compartilhadas da API: token da janela desktop, sessão de usuário e permissões."""

from __future__ import annotations

import secrets
from typing import Callable

from fastapi import Depends, Header, HTTPException, Request, status

from telesys_nfse.banco.repositorios.usuario_repo import CHAVES_PERMISSAO


def verificar_token_sessao(
    request: Request,
    x_telesys_token: str | None = Header(default=None, alias="X-Telesys-Token"),
) -> None:
    """Valida o token de sessão da janela desktop em todas as rotas da API local."""
    token_esperado: str = request.app.state.token_sessao
    if not x_telesys_token or not secrets.compare_digest(x_telesys_token, token_esperado):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão inválida ou não autorizada.",
        )


def obter_usuario_atual(
    request: Request,
    _: None = Depends(verificar_token_sessao),
    x_usuario_token: str | None = Header(default=None, alias="X-Usuario-Token"),
) -> dict:
    """Retorna o usuário autenticado na sessão atual (ou 401 se não estiver logado)."""
    if not getattr(request.app.state, "exigir_login_usuario", True):
        return {
            "id": 0,
            "usuario": "admin",
            "nome": "Administrador",
            "is_admin": True,
            "ativo": True,
            "permissoes": {k: True for k in CHAVES_PERMISSAO},
        }

    sessoes: dict[str, dict] = request.app.state.sessoes_usuario
    if not x_usuario_token or x_usuario_token not in sessoes:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Faça login para acessar o sistema.",
        )
    return sessoes[x_usuario_token]


def exigir_permissao(*chaves: str) -> Callable:
    """Dependência FastAPI que exige ao menos uma das permissões informadas (ou perfil admin)."""

    def _verificar(usuario: dict = Depends(obter_usuario_atual)) -> dict:
        if usuario.get("is_admin"):
            return usuario
        perms = usuario.get("permissoes") or {}
        if any(bool(perms.get(c)) for c in chaves):
            return usuario
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seu usuário não tem permissão para acessar este recurso.",
        )

    return _verificar


def exigir_admin(usuario: dict = Depends(obter_usuario_atual)) -> dict:
    """Dependência FastAPI restrita exclusivamente ao usuário proprietário (admin)."""
    if not usuario.get("is_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso restrito ao administrador proprietário do sistema.",
        )
    return usuario
