"""Configurações centrais do Telesys NFSe."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

NOME_APLICACAO = "Telesys NFSe"
NOME_PASTA_DADOS = "TelesysNFSe"
SERVICO_KEYRING = "TelesysNFSe"
CREDITO_DESENVOLVEDOR = "Miquéias Teles"

# URLs oficiais do Ambiente de Dados Nacional (ADN) - Contribuintes
URLS_ADN = {
    "producao": "https://adn.nfse.gov.br/contribuintes",
    "producao_restrita": "https://adn.producaorestrita.nfse.gov.br/contribuintes",
}

AMBIENTES_VALIDOS = tuple(URLS_ADN.keys())

# Dias de antecedência para alertar vencimento do certificado digital
DIAS_ALERTA_CERTIFICADO = 30


def obter_diretorio_base_codigo() -> Path:
    """Retorna o diretório base do pacote (compatível com PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "telesys_nfse"
    return Path(__file__).resolve().parent


def obter_diretorio_web() -> Path:
    """Retorna o diretório dos arquivos estáticos do frontend."""
    return obter_diretorio_base_codigo() / "web"


def obter_diretorio_icons() -> Path:
    """Retorna o diretório da pasta icons/ (compatível com execução local e PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "icons"
    # Em desenvolvimento: <raiz>/src/telesys_nfse/config.py -> <raiz>/icons
    return Path(__file__).resolve().parents[2] / "icons"


def obter_diretorio_dados() -> Path:
    """Retorna o diretório padrão de dados persistentes (%APPDATA%\\TelesysNFSe).

    Pode ser sobrescrito pela variável de ambiente TELESYS_NFSE_DATA_DIR
    (útil em testes automatizados).
    """
    sobrescrito = os.environ.get("TELESYS_NFSE_DATA_DIR")
    if sobrescrito:
        pasta = Path(sobrescrito)
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            pasta = Path(appdata) / NOME_PASTA_DADOS
        else:
            pasta = Path.home() / f".{NOME_PASTA_DADOS.lower()}"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def obter_caminho_banco() -> Path:
    """Retorna o caminho completo do arquivo SQLite principal."""
    return obter_diretorio_dados() / "telesys_nfse.db"


def obter_diretorio_backups() -> Path:
    """Retorna o diretório padrão de backups do banco SQLite."""
    pasta = obter_diretorio_dados() / "backups"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def obter_diretorio_certificados() -> Path:
    """Retorna o diretório local onde o arquivo .pfx importado é armazenado."""
    pasta = obter_diretorio_dados() / "certificados"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def gerar_token_sessao() -> str:
    """Gera um token aleatório criptograficamente seguro para proteger a API local."""
    return secrets.token_urlsafe(32)
