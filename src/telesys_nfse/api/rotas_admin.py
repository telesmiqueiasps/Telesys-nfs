"""Rotas exclusivas da aba Admin: ID validador online e gestão de usuários/permissões."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import exigir_admin
from telesys_nfse.auth.validador import validar_id_online
from telesys_nfse.banco.repositorios.config_repo import (
    obter_todas_configuracoes,
    salvar_configuracao,
)
from telesys_nfse.banco.repositorios.usuario_repo import (
    CHAVES_PERMISSAO,
    atualizar_usuario,
    criar_usuario,
    excluir_usuario,
    listar_usuarios_completo,
)

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(exigir_admin)],
)


class ValidadorPayload(BaseModel):
    id_validador: str = ""


class UsuarioCriarPayload(BaseModel):
    usuario: str = Field(..., min_length=3, max_length=32)
    nome: str = Field(..., min_length=2, max_length=80)
    senha: str = Field(..., min_length=4, max_length=128)
    permissoes: dict[str, bool] | None = None
    ativo: bool = True


class UsuarioAtualizarPayload(BaseModel):
    nome: str | None = None
    senha: str | None = None
    permissoes: dict[str, bool] | None = None
    ativo: bool | None = None


@router.get("/dados")
def obter_dados_admin(request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    return {
        "id_validador": configs.get("id_validador", ""),
        "usuarios": listar_usuarios_completo(caminho_banco),
        "chaves_permissao": list(CHAVES_PERMISSAO),
    }


@router.post("/validador")
def salvar_id_validador(payload: ValidadorPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    id_limpo = (payload.id_validador or "").strip()
    salvar_configuracao("id_validador", id_limpo, caminho_banco)

    http_client_custom = getattr(request.app.state, "http_client_validador", None)
    validacao = validar_id_online(id_limpo, http_client=http_client_custom).para_dict()
    return {
        "mensagem": "ID validador salvo.",
        "id_validador": id_limpo,
        "validacao": validacao,
    }


@router.post("/validador/testar")
def testar_validador(payload: ValidadorPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    id_alvo = (payload.id_validador or "").strip()
    if not id_alvo:
        configs = obter_todas_configuracoes(caminho_banco)
        id_alvo = configs.get("id_validador", "")

    http_client_custom = getattr(request.app.state, "http_client_validador", None)
    return validar_id_online(id_alvo, http_client=http_client_custom).para_dict()


@router.post("/usuarios")
def criar_novo_usuario(payload: UsuarioCriarPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        novo = criar_usuario(
            usuario=payload.usuario,
            nome=payload.nome,
            senha=payload.senha,
            permissoes=payload.permissoes,
            ativo=payload.ativo,
            caminho_banco=caminho_banco,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return {
        "mensagem": f"Usuário '{novo['nome']}' criado com sucesso.",
        "usuario": novo,
        "usuarios": listar_usuarios_completo(caminho_banco),
    }


@router.patch("/usuarios/{usuario_id}")
def editar_usuario(usuario_id: int, payload: UsuarioAtualizarPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        atualizado = atualizar_usuario(
            usuario_id,
            nome=payload.nome,
            senha=payload.senha if payload.senha else None,
            permissoes=payload.permissoes,
            ativo=payload.ativo,
            caminho_banco=caminho_banco,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # Atualiza sessões ativas daquele usuário (ou invalida se desativado)
    sessoes = request.app.state.sessoes_usuario
    for tok in list(sessoes.keys()):
        if sessoes[tok].get("id") == atualizado["id"]:
            if atualizado["ativo"]:
                sessoes[tok] = atualizado
            else:
                sessoes.pop(tok, None)

    return {
        "mensagem": f"Usuário '{atualizado['nome']}' atualizado.",
        "usuario": atualizado,
        "usuarios": listar_usuarios_completo(caminho_banco),
    }


@router.delete("/usuarios/{usuario_id}")
def remover_usuario(usuario_id: int, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        removido = excluir_usuario(usuario_id, caminho_banco)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not removido:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado.")

    sessoes = request.app.state.sessoes_usuario
    for tok in list(sessoes.keys()):
        if sessoes[tok].get("id") == usuario_id:
            sessoes.pop(tok, None)

    return {
        "mensagem": "Usuário removido com sucesso.",
        "usuarios": listar_usuarios_completo(caminho_banco),
    }
