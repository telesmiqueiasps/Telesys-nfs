"""Repositório de configurações gerais do sistema (com selo HMAC-SHA256 nas chaves críticas)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.seguranca.cofre_local import (
    CHAVES_CONFIG_CRITICAS,
    ErroIntegridadeBanco,
    selar_config_critica,
    verificar_selo_config_critica,
)

# Chaves que nunca podem ser gravadas no banco por segurança
CHAVES_PROIBIDAS = frozenset({"senha", "senha_certificado", "password", "pfx_password"})


def obter_configuracao(chave: str, padrao: str | None = None, caminho_banco: Path | None = None) -> str | None:
    """Lê uma configuração pela chave, validando selo HMAC para chaves críticas."""
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute("SELECT valor, selo_hmac FROM configuracoes WHERE chave = ?", (chave,)).fetchone()
    if not row:
        return padrao
    valor = str(row["valor"])
    if chave in CHAVES_CONFIG_CRITICAS and valor:
        if not verificar_selo_config_critica(selo_salvo=row["selo_hmac"], chave=chave, valor=valor):
            raise ErroIntegridadeBanco(
                f"Violação de integridade detectada: a configuração crítica '{chave}' foi adulterada fora do sistema."
            )
    return valor


def obter_todas_configuracoes(caminho_banco: Path | None = None) -> dict[str, str]:
    """Retorna todas as configurações persistidas, validando selo HMAC nas chaves críticas."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute("SELECT chave, valor, selo_hmac FROM configuracoes").fetchall()
    resultado: dict[str, str] = {}
    for r in rows:
        chave = str(r["chave"])
        valor = str(r["valor"])
        if chave in CHAVES_CONFIG_CRITICAS and valor:
            if not verificar_selo_config_critica(selo_salvo=r["selo_hmac"], chave=chave, valor=valor):
                raise ErroIntegridadeBanco(
                    f"Violação de integridade detectada: a configuração crítica '{chave}' foi adulterada fora do sistema."
                )
        resultado[chave] = valor
    return resultado


def salvar_configuracao(chave: str, valor: str, caminho_banco: Path | None = None) -> None:
    """Insere ou atualiza uma chave de configuração (aplicando selo HMAC se for crítica)."""
    if chave.lower() in CHAVES_PROIBIDAS:
        raise ValueError(f"A chave '{chave}' não pode ser armazenada no banco de dados.")
    agora = datetime.now(timezone.utc).isoformat()
    selo = selar_config_critica(chave, valor) if chave in CHAVES_CONFIG_CRITICAS else None
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            INSERT INTO configuracoes (chave, valor, atualizado_em, selo_hmac)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chave) DO UPDATE SET
                valor = excluded.valor,
                atualizado_em = excluded.atualizado_em,
                selo_hmac = excluded.selo_hmac
            """,
            (chave, valor, agora, selo),
        )


def salvar_varias_configuracoes(itens: dict[str, str], caminho_banco: Path | None = None) -> None:
    """Insere ou atualiza múltiplas chaves em uma única transação."""
    for chave in itens:
        if chave.lower() in CHAVES_PROIBIDAS:
            raise ValueError(f"A chave '{chave}' não pode ser armazenada no banco de dados.")
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        for chave, valor in itens.items():
            selo = selar_config_critica(chave, valor) if chave in CHAVES_CONFIG_CRITICAS else None
            conn.execute(
                """
                INSERT INTO configuracoes (chave, valor, atualizado_em, selo_hmac)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chave) DO UPDATE SET
                    valor = excluded.valor,
                    atualizado_em = excluded.atualizado_em,
                    selo_hmac = excluded.selo_hmac
                """,
                (chave, valor, agora, selo),
            )
