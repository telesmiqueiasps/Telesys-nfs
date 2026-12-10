"""Configurações centrais do Telesys NFSe."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

NOME_APLICACAO = "Telesys Notas"
NOME_PASTA_DADOS = "TelesysNFSe"
SERVICO_KEYRING = "TelesysNFSe"
CREDITO_DESENVOLVEDOR = "Miquéias Teles"

# URLs oficiais do Ambiente de Dados Nacional (ADN) - Contribuintes
URLS_ADN = {
    "producao": "https://adn.nfse.gov.br/contribuintes",
    "producao_restrita": "https://adn.producaorestrita.nfse.gov.br/contribuintes",
}

AMBIENTES_VALIDOS = tuple(URLS_ADN.keys())

# URLs oficiais do Ambiente Nacional da NF-e (modelo 55) — NT 2014.002 / NT 2020.001
URLS_NFE_DIST = {
    "producao": "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
    "homologacao": "https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
}

URLS_NFE_EVENTO = {
    "producao": "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
    "homologacao": "https://hom1.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
}

AMBIENTES_NFE_VALIDOS = tuple(URLS_NFE_DIST.keys())

# URLs oficiais do Ambiente Nacional do CT-e (modelo 57) — NT 2015.002 v1.05
URLS_CTE_DIST = {
    "producao": "https://www1.cte.fazenda.gov.br/CTeDistribuicaoDFe/CTeDistribuicaoDFe.asmx",
    "homologacao": "https://hom1.cte.fazenda.gov.br/CTeDistribuicaoDFe/CTeDistribuicaoDFe.asmx",
}

AMBIENTES_CTE_VALIDOS = tuple(URLS_CTE_DIST.keys())

# Tabela IBGE de UFs (cUFAutor)
UFS_IBGE: dict[str, str] = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL",
    "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR",
    "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}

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
