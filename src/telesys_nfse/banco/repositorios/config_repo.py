"""Repositório de configurações gerais do sistema."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao

# Chaves que nunca podem ser gravadas no banco por segurança
CHAVES_PROIBIDAS = frozenset({"senha", "senha_certificado", "password", "pfx_password"})


def obter_configuracao(chave: str, padrao: str | None = None, caminho_banco: Path | None = None) -> str | None:
    """Lê uma configuração pela chave."""
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute("SELECT valor FROM configuracoes WHERE chave = ?", (chave,)).fetchone()
        return str(row["valor"]) if row else padrao


def obter_todas_configuracoes(caminho_banco: Path | None = None) -> dict[str, str]:
    """Retorna todas as configurações persistidas como dicionário."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute("SELECT chave, valor FROM configuracoes").fetchall()
        return {str(r["chave"]): str(r["valor"]) for r in rows}


def salvar_configuracao(chave: str, valor: str, caminho_banco: Path | None = None) -> None:
    """Insere ou atualiza uma chave de configuração."""
    if chave.lower() in CHAVES_PROIBIDAS:
        raise ValueError(f"A chave '{chave}' não pode ser armazenada no banco de dados.")
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            INSERT INTO configuracoes (chave, valor, atualizado_em)
            VALUES (?, ?, ?)
            ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, atualizado_em = excluded.atualizado_em
            """,
            (chave, valor, agora),
        )


def salvar_varias_configuracoes(itens: dict[str, str], caminho_banco: Path | None = None) -> None:
    """Insere ou atualiza múltiplas chaves em uma única transação."""
    for chave in itens:
        if chave.lower() in CHAVES_PROIBIDAS:
            raise ValueError(f"A chave '{chave}' não pode ser armazenada no banco de dados.")
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        for chave, valor in itens.items():
            conn.execute(
                """
                INSERT INTO configuracoes (chave, valor, atualizado_em)
                VALUES (?, ?, ?)
                ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, atualizado_em = excluded.atualizado_em
                """,
                (chave, valor, agora),
            )
