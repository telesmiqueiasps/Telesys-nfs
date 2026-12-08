"""Sistema simples e versionado de migrações do banco SQLite."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import sqlite3

from telesys_nfse.banco.conexao import obter_conexao

SQL_MIGRACAO_001 = """
CREATE TABLE IF NOT EXISTS configuracoes (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS empresas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cnpj TEXT NOT NULL UNIQUE,
    raiz_cnpj TEXT NOT NULL,
    razao_social TEXT NOT NULL DEFAULT '',
    tipo TEXT NOT NULL DEFAULT 'FILIAL' CHECK (tipo IN ('MATRIZ', 'FILIAL')),
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documentos_dfe (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita')),
    cnpj_consulta TEXT NOT NULL,
    nsu INTEGER NOT NULL,
    chave_acesso TEXT,
    tipo_documento TEXT NOT NULL,
    tipo_evento TEXT,
    xml_original TEXT NOT NULL,
    hash_xml TEXT NOT NULL,
    data_recebimento TEXT NOT NULL,
    UNIQUE(ambiente, cnpj_consulta, nsu)
);

CREATE TABLE IF NOT EXISTS notas_fiscais (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita')),
    chave_acesso TEXT NOT NULL,
    numero TEXT,
    serie TEXT,
    data_emissao TEXT,
    competencia TEXT,
    cnpj_prestador TEXT,
    nome_prestador TEXT,
    cnpj_tomador TEXT,
    nome_tomador TEXT,
    cnpj_intermediario TEXT,
    nome_intermediario TEXT,
    papel_empresa TEXT,
    codigo_municipio TEXT,
    municipio TEXT,
    uf TEXT,
    valor_servicos REAL NOT NULL DEFAULT 0,
    valor_iss REAL NOT NULL DEFAULT 0,
    iss_retido INTEGER NOT NULL DEFAULT 0,
    valor_retencoes REAL NOT NULL DEFAULT 0,
    valor_liquido REAL NOT NULL DEFAULT 0,
    valor_ibs REAL DEFAULT 0,
    valor_cbs REAL DEFAULT 0,
    situacao TEXT NOT NULL DEFAULT 'ATIVA',
    chave_substituta TEXT,
    chave_substituida TEXT,
    documento_dfe_id INTEGER REFERENCES documentos_dfe(id),
    atualizado_em TEXT NOT NULL,
    UNIQUE(ambiente, chave_acesso)
);

CREATE TABLE IF NOT EXISTS eventos_nota (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita')),
    chave_acesso TEXT NOT NULL,
    tipo_evento TEXT NOT NULL,
    sequencia INTEGER NOT NULL DEFAULT 1,
    data_evento TEXT,
    descricao TEXT,
    protocolo TEXT,
    documento_dfe_id INTEGER REFERENCES documentos_dfe(id),
    aplicado INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    UNIQUE(ambiente, chave_acesso, tipo_evento, sequencia)
);

CREATE TABLE IF NOT EXISTS controle_nsu (
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita')),
    cnpj_consulta TEXT NOT NULL,
    ultimo_nsu INTEGER NOT NULL DEFAULT 0,
    max_nsu INTEGER NOT NULL DEFAULT 0,
    ultima_sincronizacao TEXT,
    PRIMARY KEY (ambiente, cnpj_consulta)
);

CREATE TABLE IF NOT EXISTS log_sincronizacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita')),
    cnpj_consulta TEXT NOT NULL,
    inicio_em TEXT NOT NULL,
    fim_em TEXT,
    nsu_inicial INTEGER NOT NULL DEFAULT 0,
    nsu_final INTEGER NOT NULL DEFAULT 0,
    documentos_baixados INTEGER NOT NULL DEFAULT 0,
    notas_inseridas INTEGER NOT NULL DEFAULT 0,
    eventos_processados INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    mensagem TEXT
);

CREATE INDEX IF NOT EXISTS idx_dfe_chave ON documentos_dfe(ambiente, chave_acesso);
CREATE INDEX IF NOT EXISTS idx_notas_competencia ON notas_fiscais(ambiente, competencia);
CREATE INDEX IF NOT EXISTS idx_notas_emissao ON notas_fiscais(ambiente, data_emissao);
CREATE INDEX IF NOT EXISTS idx_notas_prestador ON notas_fiscais(cnpj_prestador);
CREATE INDEX IF NOT EXISTS idx_notas_situacao ON notas_fiscais(ambiente, situacao);
CREATE INDEX IF NOT EXISTS idx_eventos_chave ON eventos_nota(ambiente, chave_acesso);
CREATE INDEX IF NOT EXISTS idx_log_sync_data ON log_sincronizacao(inicio_em DESC);
"""


def _migrar_001(conn: sqlite3.Connection) -> None:
    conn.executescript(SQL_MIGRACAO_001)


MIGRACOES: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "estrutura_inicial", _migrar_001),
]


def executar_migracoes(caminho_banco: Path | None = None) -> list[int]:
    """Executa todas as migrações pendentes em ordem e retorna as versões aplicadas."""
    aplicadas_agora: list[int] = []
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                versao INTEGER PRIMARY KEY,
                nome TEXT NOT NULL,
                aplicada_em TEXT NOT NULL
            )
            """
        )
        linhas = conn.execute("SELECT versao FROM schema_migrations").fetchall()
        existentes = {int(linha["versao"]) for linha in linhas}

        for versao, nome, funcao in MIGRACOES:
            if versao in existentes:
                continue
            funcao(conn)
            agora = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO schema_migrations (versao, nome, aplicada_em) VALUES (?, ?, ?)",
                (versao, nome, agora),
            )
            aplicadas_agora.append(versao)
    return aplicadas_agora
