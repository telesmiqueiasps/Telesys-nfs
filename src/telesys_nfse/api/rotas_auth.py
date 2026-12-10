"""Rotas de autenticação (cards de login, login com validação online e logout)."""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import obter_usuario_atual, verificar_token_sessao
from telesys_nfse.auth.validador import (
    CHAVE_PUBLICA_ED25519_PADRAO,
    URL_VALIDADOR_ASSINADO_PADRAO,
    validar_id_online,
    validar_licenca_assinada_ed25519,
)
from telesys_nfse.banco.repositorios.config_repo import (
    obter_todas_configuracoes,
    salvar_configuracao,
)
from telesys_nfse.banco.repositorios.usuario_repo import (
    autenticar_usuario,
    listar_usuarios_para_login,
)
from telesys_nfse.seguranca.cofre_local import ErroIntegridadeBanco
from telesys_nfse.seguranca.hardware import obter_machine_id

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
    try:
        usuario = autenticar_usuario(payload.usuario, payload.senha, caminho_banco)
    except ErroIntegridadeBanco as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário ou senha incorretos.",
        )

    validacao_dict = None
    # O admin proprietário entra sem validação online para poder configurar o ID validador e a segurança
    if not usuario["is_admin"]:
        try:
            configs = obter_todas_configuracoes(caminho_banco)
        except ErroIntegridadeBanco as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        id_validador = configs.get("id_validador", "")
        http_client_custom = getattr(request.app.state, "http_client_validador", None)
        exigir_ed25519 = configs.get("exigir_assinatura_ed25519", "0") == "1"

        if exigir_ed25519:
            resultado = validar_licenca_assinada_ed25519(
                id_validador,
                machine_id=obter_machine_id(),
                chave_publica_b64=configs.get("ed25519_chave_publica") or CHAVE_PUBLICA_ED25519_PADRAO,
                url_funcao=configs.get("url_validador_assinado") or URL_VALIDADOR_ASSINADO_PADRAO,
                token_cache=configs.get("licenca_token_assinado", ""),
                http_client=http_client_custom,
            )
            if resultado.autorizado and resultado.token_assinado:
                salvar_configuracao("licenca_token_assinado", resultado.token_assinado, caminho_banco)
        else:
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
