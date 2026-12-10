"""Rotas de autenticação (cards de login, login com validação online e logout)."""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import obter_usuario_atual, verificar_token_sessao
from telesys_nfse.auth.validador import validar_id_online
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.usuario_repo import (
    autenticar_usuario,
    listar_usuarios_para_login,
)

router = APIRouter(
    prefix="/api/auth",
    tags=["auth"],
    dependencies=[Depends(verificar_token_sessao)],
)


class LoginPayload(BaseModel):
    usuario: str = Field(..., min_length=1)
    senha: str = Field(..., min_length=1)


@router.get("/usuarios")
def listar_cards_login(request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    return {
        "usuarios": listar_usuarios_para_login(caminho_banco),
        "tema": configs.get("tema", "claro"),
    }


@router.post("/login")
def efetuar_login(payload: LoginPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    usuario = autenticar_usuario(payload.usuario, payload.senha, caminho_banco)
    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário ou senha incorretos.",
        )

    validacao_dict = None
    # O admin proprietário entra sem validação online para poder configurar o ID validador
    if not usuario["is_admin"]:
        configs = obter_todas_configuracoes(caminho_banco)
        id_validador = configs.get("id_validador", "")
        http_client_custom = getattr(request.app.state, "http_client_validador", None)
        resultado = validar_id_online(id_validador, http_client=http_client_custom)
        validacao_dict = resultado.para_dict()
        if not resultado.autorizado:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=resultado.mensagem,
            )

    token_usuario = secrets.token_urlsafe(32)
    request.app.state.sessoes_usuario[token_usuario] = usuario

    return {
        "token_usuario": token_usuario,
        "usuario": usuario,
        "validacao": validacao_dict,
    }


@router.post("/logout")
def efetuar_logout(
    request: Request,
    x_usuario_token: str | None = Header(default=None, alias="X-Usuario-Token"),
) -> dict:
    if x_usuario_token:
        request.app.state.sessoes_usuario.pop(x_usuario_token, None)
    return {"mensagem": "Sessão encerrada."}


@router.get("/me")
def obter_sessao_atual(usuario: dict = Depends(obter_usuario_atual)) -> dict:
    return {"usuario": usuario}
