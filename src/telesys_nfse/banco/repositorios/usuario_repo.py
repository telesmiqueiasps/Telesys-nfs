"""Repositório de usuários e permissões (multiusuário + admin proprietário)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.auth.senhas import gerar_hash_senha, verificar_senha
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.seguranca.cofre_local import (
    ErroIntegridadeBanco,
    selar_usuario,
    verificar_selo_usuario,
)

CHAVES_PERMISSAO = (
    "painel",
    "notas",
    "nfe",
    "pdf",
    "exportacao",
    "sincronizacao",
    "configuracoes",
)

PERMISSOES_PADRAO_USUARIO = {
    "painel": True,
    "notas": True,
    "nfe": True,
    "pdf": True,
    "exportacao": True,
    "sincronizacao": False,
    "configuracoes": False,
}

REGEX_LOGIN = re.compile(r"^[a-z0-9._-]{3,32}$")


def normalizar_permissoes(permissoes: dict | None, *, is_admin: bool = False) -> dict[str, bool]:
    if is_admin:
        return {k: True for k in CHAVES_PERMISSAO}
    base = dict(PERMISSOES_PADRAO_USUARIO)
    if isinstance(permissoes, dict):
        for k in CHAVES_PERMISSAO:
            if k in permissoes:
                base[k] = bool(permissoes[k])
    return base


def _formatar_usuario(row) -> dict:
    is_admin = bool(row["is_admin"])
    try:
        perms_raw = json.loads(row["permissoes"] or "{}")
    except ValueError:
        perms_raw = {}
    return {
        "id": int(row["id"]),
        "usuario": str(row["usuario"]),
        "nome": str(row["nome"]),
        "is_admin": is_admin,
        "ativo": bool(row["ativo"]),
        "permissoes": normalizar_permissoes(perms_raw, is_admin=is_admin),
        "criado_em": str(row["criado_em"]),
        "atualizado_em": str(row["atualizado_em"]),
    }


def listar_usuarios_para_login(caminho_banco: Path | None = None) -> list[dict]:
    """Retorna apenas os dados públicos necessários para os cards da tela de login."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, usuario, nome, is_admin
            FROM usuarios
            WHERE ativo = 1
            ORDER BY CASE WHEN is_admin = 1 THEN 0 ELSE 1 END, LOWER(nome) ASC
            """
        ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "usuario": str(r["usuario"]),
            "nome": str(r["nome"]),
            "is_admin": bool(r["is_admin"]),
        }
        for r in rows
    ]


def listar_usuarios_completo(caminho_banco: Path | None = None) -> list[dict]:
    """Retorna todos os usuários (inclusive inativos) com suas permissões para a aba Admin."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, usuario, nome, is_admin, ativo, permissoes, criado_em, atualizado_em
            FROM usuarios
            ORDER BY CASE WHEN is_admin = 1 THEN 0 ELSE 1 END, LOWER(nome) ASC
            """
        ).fetchall()
    return [_formatar_usuario(r) for r in rows]


def autenticar_usuario(
    usuario: str,
    senha: str,
    caminho_banco: Path | None = None,
) -> dict | None:
    """Valida usuário e senha; retorna os dados do usuário ou None se inválido/inativo."""
    login_norm = (usuario or "").strip().lower()
    if not login_norm or not senha:
        return None
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT id, usuario, nome, senha_hash, is_admin, ativo, permissoes, criado_em, atualizado_em, selo_hmac
            FROM usuarios
            WHERE LOWER(usuario) = ?
            """,
            (login_norm,),
        ).fetchone()
    if not row or not row["ativo"]:
        return None
    if not verificar_selo_usuario(
        selo_salvo=row["selo_hmac"],
        usuario=str(row["usuario"]),
        nome=str(row["nome"]),
        senha_hash=str(row["senha_hash"]),
        is_admin=bool(row["is_admin"]),
        ativo=bool(row["ativo"]),
        permissoes_json=str(row["permissoes"] or "{}"),
    ):
        raise ErroIntegridadeBanco(
            "Violação de integridade detectada no banco local: o registro deste usuário foi alterado fora do sistema."
        )
    if not verificar_senha(senha, str(row["senha_hash"])):
        return None
    return _formatar_usuario(row)


def criar_usuario(
    *,
    usuario: str,
    nome: str,
    senha: str,
    permissoes: dict | None = None,
    ativo: bool = True,
    caminho_banco: Path | None = None,
) -> dict:
    """Cria um novo usuário comum (apenas o admin proprietário pode criar)."""
    login_norm = (usuario or "").strip().lower()
    if not REGEX_LOGIN.match(login_norm):
        raise ValueError(
            "Login inválido. Use de 3 a 32 caracteres (letras minúsculas, números, ponto, traço ou sublinhado)."
        )
    nome_limpo = (nome or "").strip()
    if len(nome_limpo) < 2:
        raise ValueError("Informe o nome do usuário (mínimo 2 caracteres).")
    if len(senha or "") < 4:
        raise ValueError("A senha deve ter pelo menos 4 caracteres.")

    perms = normalizar_permissoes(permissoes, is_admin=False)
    agora = datetime.now(timezone.utc).isoformat()
    senha_hash = gerar_hash_senha(senha)

    perms_json = json.dumps(perms)
    selo = selar_usuario(
        usuario=login_norm,
        nome=nome_limpo,
        senha_hash=senha_hash,
        is_admin=False,
        ativo=ativo,
        permissoes_json=perms_json,
    )

    with obter_conexao(caminho_banco) as conn:
        existente = conn.execute(
            "SELECT 1 FROM usuarios WHERE LOWER(usuario) = ?", (login_norm,)
        ).fetchone()
        if existente:
            raise ValueError(f"Já existe um usuário com o login '{login_norm}'.")

        cur = conn.execute(
            """
            INSERT INTO usuarios (usuario, nome, senha_hash, is_admin, ativo, permissoes, criado_em, atualizado_em, selo_hmac)
            VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?)
            """,
            (login_norm, nome_limpo, senha_hash, 1 if ativo else 0, perms_json, agora, agora, selo),
        )
        row = conn.execute(
            "SELECT id, usuario, nome, is_admin, ativo, permissoes, criado_em, atualizado_em FROM usuarios WHERE id = ?",
            (int(cur.lastrowid),),
        ).fetchone()
    return _formatar_usuario(row)


def atualizar_usuario(
    usuario_id: int,
    *,
    nome: str | None = None,
    senha: str | None = None,
    permissoes: dict | None = None,
    ativo: bool | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Atualiza dados, senha ou permissões de um usuário."""
    with obter_conexao(caminho_banco) as conn:
        atual = conn.execute(
            "SELECT id, usuario, nome, senha_hash, is_admin, ativo, permissoes, criado_em, atualizado_em FROM usuarios WHERE id = ?",
            (int(usuario_id),),
        ).fetchone()
        if not atual:
            raise KeyError("Usuário não encontrado.")

        is_admin = bool(atual["is_admin"])
        if is_admin and ativo is False:
            raise ValueError("Não é permitido desativar o usuário administrador principal.")

        novo_nome = atual["nome"] if nome is None else nome.strip()
        if len(novo_nome) < 2:
            raise ValueError("Nome inválido.")

        novo_ativo = int(atual["ativo"]) if ativo is None else (1 if ativo else 0)
        if permissoes is not None:
            novas_perms = normalizar_permissoes(permissoes, is_admin=is_admin)
            perms_json = json.dumps(novas_perms)
        else:
            perms_json = str(atual["permissoes"])

        agora = datetime.now(timezone.utc).isoformat()
        hash_final = str(atual["senha_hash"])
        if senha:
            if len(senha) < 4:
                raise ValueError("A nova senha deve ter pelo menos 4 caracteres.")
            hash_final = gerar_hash_senha(senha)

        selo = selar_usuario(
            usuario=str(atual["usuario"]),
            nome=novo_nome,
            senha_hash=hash_final,
            is_admin=is_admin,
            ativo=bool(novo_ativo),
            permissoes_json=perms_json,
        )
        conn.execute(
            """
            UPDATE usuarios
            SET nome = ?, senha_hash = ?, ativo = ?, permissoes = ?, atualizado_em = ?, selo_hmac = ?
            WHERE id = ?
            """,
            (novo_nome, hash_final, novo_ativo, perms_json, agora, selo, int(usuario_id)),
        )

        row = conn.execute(
            "SELECT id, usuario, nome, is_admin, ativo, permissoes, criado_em, atualizado_em FROM usuarios WHERE id = ?",
            (int(usuario_id),),
        ).fetchone()
    return _formatar_usuario(row)


def excluir_usuario(usuario_id: int, caminho_banco: Path | None = None) -> bool:
    """Remove um usuário comum (impede remover o admin principal)."""
    with obter_conexao(caminho_banco) as conn:
        atual = conn.execute("SELECT is_admin FROM usuarios WHERE id = ?", (int(usuario_id),)).fetchone()
        if not atual:
            return False
        if atual["is_admin"]:
            raise ValueError("Não é permitido excluir o usuário administrador principal.")
        cur = conn.execute("DELETE FROM usuarios WHERE id = ?", (int(usuario_id),))
        return cur.rowcount > 0
