"""Gerenciamento de conexões e transações SQLite."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from telesys_nfse.config import obter_caminho_banco


def criar_conexao(caminho_banco: Path | None = None) -> sqlite3.Connection:
    """Abre uma conexão SQLite configurada com WAL e integridade referencial."""
    caminho = caminho_banco or obter_caminho_banco()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(caminho), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


@contextmanager
def obter_conexao(caminho_banco: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager que abre conexão, faz commit em sucesso e rollback em erro."""
    conn = criar_conexao(caminho_banco)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
