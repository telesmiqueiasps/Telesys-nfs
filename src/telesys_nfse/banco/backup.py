"""Rotinas de backup seguro do banco SQLite."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from telesys_nfse.config import obter_caminho_banco, obter_diretorio_backups


def criar_backup_banco(
    caminho_banco: Path | None = None,
    diretorio_destino: Path | None = None,
) -> dict[str, str | int]:
    """Cria uma cópia consistente do banco SQLite usando a API nativa de backup."""
    origem = caminho_banco or obter_caminho_banco()
    if not origem.exists():
        raise FileNotFoundError(f"Banco de dados não encontrado em {origem}")

    destino_dir = diretorio_destino or obter_diretorio_backups()
    destino_dir.mkdir(parents=True, exist_ok=True)

    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    arquivo_destino = destino_dir / f"telesys_nfse_backup_{carimbo}.db"

    conn_origem = sqlite3.connect(str(origem))
    conn_destino = sqlite3.connect(str(arquivo_destino))
    try:
        conn_origem.backup(conn_destino)
    finally:
        conn_destino.close()
        conn_origem.close()

    tamanho = arquivo_destino.stat().st_size
    return {
        "arquivo": arquivo_destino.name,
        "caminho": str(arquivo_destino),
        "tamanho_bytes": tamanho,
        "criado_em": datetime.now().isoformat(timespec="seconds"),
    }


def listar_backups(diretorio_destino: Path | None = None) -> list[dict[str, str | int]]:
    """Lista os backups disponíveis ordenados do mais recente para o mais antigo."""
    destino_dir = diretorio_destino or obter_diretorio_backups()
    if not destino_dir.exists():
        return []

    arquivos = sorted(
        destino_dir.glob("telesys_nfse_backup_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    resultado: list[dict[str, str | int]] = []
    for arq in arquivos:
        stat = arq.stat()
        resultado.append(
            {
                "arquivo": arq.name,
                "caminho": str(arq),
                "tamanho_bytes": stat.st_size,
                "criado_em": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return resultado
