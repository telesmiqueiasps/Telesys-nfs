"""Rotas exclusivas da aba Admin: ID validador online e gestão de usuários/permissões."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import exigir_admin
from telesys_nfse.auth.validador import (
    CHAVE_PUBLICA_ED25519_PADRAO,
    URL_VALIDADOR_ASSINADO_PADRAO,
    validar_id_online,
    validar_licenca_assinada_ed25519,
)
from telesys_nfse.banco.repositorios.config_repo import (
    obter_todas_configuracoes,
    salvar_configuracao,
    salvar_varias_configuracoes,
)
from telesys_nfse.banco.repositorios.usuario_repo import (
    CHAVES_PERMISSAO,
    atualizar_usuario,
    criar_usuario,
    excluir_usuario,
    listar_usuarios_completo,
)
from telesys_nfse.seguranca.hardware import obter_machine_id
from telesys_nfse.seguranca.manutencao_banco import (
    criptografar_xmls_pendentes_banco,
    status_criptografia_banco,
)

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(exigir_admin)],
)


class ValidadorPayload(BaseModel):
    id_validador: str = ""


class SegurancaConfigPayload(BaseModel):
    exigir_assinatura_ed25519: bool = False
    ed25519_chave_publica: str = ""
    url_validador_assinado: str = URL_VALIDADOR_ASSINADO_PADRAO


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
        "machine_id": obter_machine_id(),
        "criptografia": status_criptografia_banco(caminho_banco),
        "exigir_assinatura_ed25519": configs.get("exigir_assinatura_ed25519", "0") == "1",
        "ed25519_chave_publica": configs.get("ed25519_chave_publica") or CHAVE_PUBLICA_ED25519_PADRAO,
        "url_validador_assinado": configs.get("url_validador_assinado") or URL_VALIDADOR_ASSINADO_PADRAO,
        "usuarios": listar_usuarios_completo(caminho_banco),
        "chaves_permissao": list(CHAVES_PERMISSAO),
    }


@router.post("/seguranca/configurar")
def salvar_configuracoes_seguranca(payload: SegurancaConfigPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    pub = (payload.ed25519_chave_publica or "").strip() or CHAVE_PUBLICA_ED25519_PADRAO
    url = (payload.url_validador_assinado or "").strip() or URL_VALIDADOR_ASSINADO_PADRAO
    if payload.exigir_assinatura_ed25519 and not pub:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe a Chave Pública Ed25519 antes de ativar a exigência de assinatura.",
        )
    salvar_varias_configuracoes(
        {
            "exigir_assinatura_ed25519": "1" if payload.exigir_assinatura_ed25519 else "0",
            "ed25519_chave_publica": pub,
            "url_validador_assinado": url,
        },
        caminho_banco,
    )
    return {
        "mensagem": "Configurações de segurança e licença Ed25519 salvas e seladas com HMAC.",
        "exigir_assinatura_ed25519": payload.exigir_assinatura_ed25519,
    }


@router.post("/seguranca/criptografar-xmls")
def criptografar_xmls_banco(request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    res = criptografar_xmls_pendentes_banco(caminho_banco)
    res["mensagem"] = (
        f"Criptografia AES-256-GCM concluída: {res['criptografados_agora']} XML(s) criptografado(s) agora "
        f"({res['cifrados']} de {res['total_xmls']} protegido(s))."
    )
    return res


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
    configs = obter_todas_configuracoes(caminho_banco)
    id_alvo = (payload.id_validador or "").strip() or configs.get("id_validador", "")
    http_client_custom = getattr(request.app.state, "http_client_validador", None)

    if configs.get("exigir_assinatura_ed25519", "0") == "1":
        res = validar_licenca_assinada_ed25519(
            id_alvo,
            machine_id=obter_machine_id(),
            chave_publica_b64=configs.get("ed25519_chave_publica") or CHAVE_PUBLICA_ED25519_PADRAO,
            url_funcao=configs.get("url_validador_assinado") or URL_VALIDADOR_ASSINADO_PADRAO,
            token_cache=configs.get("licenca_token_assinado", ""),
            http_client=http_client_custom,
        )
        if res.autorizado and res.token_assinado:
            salvar_configuracao("licenca_token_assinado", res.token_assinado, caminho_banco)
        return res.para_dict()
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
