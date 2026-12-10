"""Sistema simples e versionado de migrações do banco SQLite."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import json
import sqlite3

from telesys_nfse.auth.senhas import gerar_hash_senha
from telesys_nfse.banco.backup import criar_backup_banco
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.seguranca.cofre_local import (
    CHAVES_CONFIG_CRITICAS,
    selar_config_critica,
    selar_usuario,
)

USUARIO_ADMIN_PADRAO = "admin"
SENHA_ADMIN_PADRAO = "Josa1972.Telesys"
PERMISSOES_TOTAIS = {
    "painel": True,
    "notas": True,
    "nfe": True,
    "pdf": True,
    "exportacao": True,
    "sincronizacao": True,
    "configuracoes": True,
}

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


SQL_MIGRACAO_002 = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    ativo INTEGER NOT NULL DEFAULT 1,
    permissoes TEXT NOT NULL DEFAULT '{}',
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
"""


def _migrar_001(conn: sqlite3.Connection) -> None:
    conn.executescript(SQL_MIGRACAO_001)


def _migrar_002(conn: sqlite3.Connection) -> None:
    conn.executescript(SQL_MIGRACAO_002)
    existe = conn.execute(
        "SELECT 1 FROM usuarios WHERE LOWER(usuario) = ?",
        (USUARIO_ADMIN_PADRAO,),
    ).fetchone()
    if not existe:
        agora = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO usuarios (usuario, nome, senha_hash, is_admin, ativo, permissoes, criado_em, atualizado_em)
            VALUES (?, ?, ?, 1, 1, ?, ?, ?)
            """,
            (
                USUARIO_ADMIN_PADRAO,
                "Administrador",
                gerar_hash_senha(SENHA_ADMIN_PADRAO),
                json.dumps(PERMISSOES_TOTAIS),
                agora,
                agora,
            ),
        )


SQL_MIGRACAO_003 = """
PRAGMA foreign_keys = OFF;

-- 1. Generalizar controle_nsu por (tipo_servico, ambiente, cnpj_consulta) + trava de consumo indevido
CREATE TABLE controle_nsu_novo (
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    ultimo_nsu INTEGER NOT NULL DEFAULT 0,
    max_nsu INTEGER NOT NULL DEFAULT 0,
    ultima_sincronizacao TEXT,
    proxima_consulta_em TEXT,
    ultimo_cstat TEXT,
    PRIMARY KEY (tipo_servico, ambiente, cnpj_consulta)
);

INSERT INTO controle_nsu_novo (tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao)
SELECT 'NFSE', ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao
FROM controle_nsu;

DROP TABLE controle_nsu;
ALTER TABLE controle_nsu_novo RENAME TO controle_nsu;

-- 2. Generalizar documentos_dfe para NFSE e NFE (preservando IDs existentes referenciados por notas_fiscais/eventos_nota)
CREATE TABLE documentos_dfe_novo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    nsu INTEGER NOT NULL,
    chave_acesso TEXT,
    tipo_documento TEXT NOT NULL,
    tipo_evento TEXT,
    schema_xml TEXT,
    conteudo_tipo TEXT,
    xml_original TEXT NOT NULL,
    hash_xml TEXT NOT NULL,
    data_recebimento TEXT NOT NULL,
    UNIQUE(tipo_servico, ambiente, cnpj_consulta, nsu)
);

INSERT INTO documentos_dfe_novo (
    id, tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso, tipo_documento,
    tipo_evento, xml_original, hash_xml, data_recebimento
)
SELECT
    id, 'NFSE', ambiente, cnpj_consulta, nsu, chave_acesso, tipo_documento,
    tipo_evento, xml_original, hash_xml, data_recebimento
FROM documentos_dfe;

DROP TABLE documentos_dfe;
ALTER TABLE documentos_dfe_novo RENAME TO documentos_dfe;
CREATE INDEX IF NOT EXISTS idx_dfe_chave ON documentos_dfe(tipo_servico, ambiente, chave_acesso);

-- 3. Generalizar log_sincronizacao para NFSE e NFE
CREATE TABLE log_sincronizacao_novo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    inicio_em TEXT NOT NULL,
    fim_em TEXT,
    nsu_inicial INTEGER NOT NULL DEFAULT 0,
    nsu_final INTEGER NOT NULL DEFAULT 0,
    documentos_baixados INTEGER NOT NULL DEFAULT 0,
    notas_inseridas INTEGER NOT NULL DEFAULT 0,
    eventos_processados INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    ultimo_cstat TEXT,
    proxima_consulta_em TEXT,
    mensagem TEXT
);

INSERT INTO log_sincronizacao_novo (
    id, tipo_servico, ambiente, cnpj_consulta, inicio_em, fim_em,
    nsu_inicial, nsu_final, documentos_baixados, notas_inseridas,
    eventos_processados, status, mensagem
)
SELECT
    id, 'NFSE', ambiente, cnpj_consulta, inicio_em, fim_em,
    nsu_inicial, nsu_final, documentos_baixados, notas_inseridas,
    eventos_processados, status, mensagem
FROM log_sincronizacao;

DROP TABLE log_sincronizacao;
ALTER TABLE log_sincronizacao_novo RENAME TO log_sincronizacao;
CREATE INDEX IF NOT EXISTS idx_log_sync_data ON log_sincronizacao(tipo_servico, inicio_em DESC);

-- 4. Tabelas dedicadas de NF-e (modelo 55)
CREATE TABLE IF NOT EXISTS nfe_notas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'homologacao')),
    chave_acesso TEXT NOT NULL,
    numero TEXT,
    serie TEXT,
    data_emissao TEXT,
    cnpj_emitente TEXT,
    nome_emitente TEXT,
    uf_emitente TEXT,
    cnpj_destinatario TEXT,
    nome_destinatario TEXT,
    tp_nf TEXT,
    valor_total REAL NOT NULL DEFAULT 0,
    valor_icms REAL NOT NULL DEFAULT 0,
    valor_ipi REAL NOT NULL DEFAULT 0,
    valor_ibs REAL DEFAULT 0,
    valor_cbs REAL DEFAULT 0,
    situacao TEXT NOT NULL DEFAULT 'AUTORIZADA',
    tem_xml_completo INTEGER NOT NULL DEFAULT 0,
    status_manifestacao TEXT NOT NULL DEFAULT 'PENDENTE',
    aguardando_xml INTEGER NOT NULL DEFAULT 0,
    protocolo TEXT,
    resumo_dfe_id INTEGER REFERENCES documentos_dfe(id),
    completo_dfe_id INTEGER REFERENCES documentos_dfe(id),
    atualizado_em TEXT NOT NULL,
    UNIQUE(ambiente, chave_acesso)
);

CREATE TABLE IF NOT EXISTS nfe_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'homologacao')),
    chave_acesso TEXT NOT NULL,
    tp_evento TEXT NOT NULL,
    sequencia INTEGER NOT NULL DEFAULT 1,
    c_orgao TEXT,
    data_evento TEXT,
    descricao TEXT,
    justificativa TEXT,
    protocolo TEXT,
    documento_dfe_id INTEGER REFERENCES documentos_dfe(id),
    aplicado INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    UNIQUE(ambiente, chave_acesso, tp_evento, sequencia)
);

CREATE TABLE IF NOT EXISTS nfe_manifestacoes_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'homologacao')),
    chave_acesso TEXT NOT NULL,
    cnpj_autor TEXT NOT NULL,
    tp_evento TEXT NOT NULL,
    justificativa TEXT,
    cstat TEXT,
    xmotivo TEXT,
    protocolo TEXT,
    usuario TEXT,
    criado_em TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_nfe_emissao ON nfe_notas(ambiente, data_emissao);
CREATE INDEX IF NOT EXISTS idx_nfe_emitente ON nfe_notas(cnpj_emitente);
CREATE INDEX IF NOT EXISTS idx_nfe_situacao ON nfe_notas(ambiente, situacao);
CREATE INDEX IF NOT EXISTS idx_nfe_completo ON nfe_notas(ambiente, tem_xml_completo);
CREATE INDEX IF NOT EXISTS idx_nfe_eventos_chave ON nfe_eventos(ambiente, chave_acesso);
CREATE INDEX IF NOT EXISTS idx_nfe_manif_chave ON nfe_manifestacoes_log(ambiente, chave_acesso);

PRAGMA foreign_keys = ON;
"""


def _migrar_003(conn: sqlite3.Connection) -> None:
    conn.executescript(SQL_MIGRACAO_003)
    # Atualiza permissões do admin para incluir 'nfe'
    conn.execute(
        "UPDATE usuarios SET permissoes = ? WHERE is_admin = 1",
        (json.dumps(PERMISSOES_TOTAIS),),
    )


SQL_MIGRACAO_004 = """
PRAGMA foreign_keys = OFF;

-- 1. Ampliar CHECK de tipo_servico em controle_nsu para incluir CTE
CREATE TABLE controle_nsu_cte (
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE', 'CTE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    ultimo_nsu INTEGER NOT NULL DEFAULT 0,
    max_nsu INTEGER NOT NULL DEFAULT 0,
    ultima_sincronizacao TEXT,
    proxima_consulta_em TEXT,
    ultimo_cstat TEXT,
    PRIMARY KEY (tipo_servico, ambiente, cnpj_consulta)
);

INSERT INTO controle_nsu_cte (
    tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
    ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
)
SELECT
    tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
    ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
FROM controle_nsu;

DROP TABLE controle_nsu;
ALTER TABLE controle_nsu_cte RENAME TO controle_nsu;

-- 2. Ampliar CHECK de tipo_servico em documentos_dfe para incluir CTE (preservando IDs)
CREATE TABLE documentos_dfe_cte (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE', 'CTE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    nsu INTEGER NOT NULL,
    chave_acesso TEXT,
    tipo_documento TEXT NOT NULL,
    tipo_evento TEXT,
    schema_xml TEXT,
    conteudo_tipo TEXT,
    xml_original TEXT NOT NULL,
    hash_xml TEXT NOT NULL,
    data_recebimento TEXT NOT NULL,
    UNIQUE(tipo_servico, ambiente, cnpj_consulta, nsu)
);

INSERT INTO documentos_dfe_cte (
    id, tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso, tipo_documento,
    tipo_evento, schema_xml, conteudo_tipo, xml_original, hash_xml, data_recebimento
)
SELECT
    id, tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso, tipo_documento,
    tipo_evento, schema_xml, conteudo_tipo, xml_original, hash_xml, data_recebimento
FROM documentos_dfe;

DROP TABLE documentos_dfe;
ALTER TABLE documentos_dfe_cte RENAME TO documentos_dfe;
CREATE INDEX IF NOT EXISTS idx_dfe_chave ON documentos_dfe(tipo_servico, ambiente, chave_acesso);

-- 3. Ampliar CHECK de tipo_servico em log_sincronizacao para incluir CTE
CREATE TABLE log_sincronizacao_cte (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo_servico TEXT NOT NULL DEFAULT 'NFSE' CHECK (tipo_servico IN ('NFSE', 'NFE', 'CTE')),
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'producao_restrita', 'homologacao')),
    cnpj_consulta TEXT NOT NULL,
    inicio_em TEXT NOT NULL,
    fim_em TEXT,
    nsu_inicial INTEGER NOT NULL DEFAULT 0,
    nsu_final INTEGER NOT NULL DEFAULT 0,
    documentos_baixados INTEGER NOT NULL DEFAULT 0,
    notas_inseridas INTEGER NOT NULL DEFAULT 0,
    eventos_processados INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    ultimo_cstat TEXT,
    proxima_consulta_em TEXT,
    mensagem TEXT
);

INSERT INTO log_sincronizacao_cte (
    id, tipo_servico, ambiente, cnpj_consulta, inicio_em, fim_em,
    nsu_inicial, nsu_final, documentos_baixados, notas_inseridas,
    eventos_processados, status, ultimo_cstat, proxima_consulta_em, mensagem
)
SELECT
    id, tipo_servico, ambiente, cnpj_consulta, inicio_em, fim_em,
    nsu_inicial, nsu_final, documentos_baixados, notas_inseridas,
    eventos_processados, status, ultimo_cstat, proxima_consulta_em, mensagem
FROM log_sincronizacao;

DROP TABLE log_sincronizacao;
ALTER TABLE log_sincronizacao_cte RENAME TO log_sincronizacao;
CREATE INDEX IF NOT EXISTS idx_log_sync_data ON log_sincronizacao(tipo_servico, inicio_em DESC);

-- 4. Tabelas dedicadas de CT-e (modelo 57; modelos 67/64 guardados com alerta)
CREATE TABLE IF NOT EXISTS cte_notas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'homologacao')),
    chave_acesso TEXT NOT NULL,
    modelo TEXT NOT NULL DEFAULT '57',
    numero TEXT,
    serie TEXT,
    tp_cte TEXT NOT NULL DEFAULT '0',
    modal TEXT NOT NULL DEFAULT '01',
    data_emissao TEXT,
    cnpj_emitente TEXT,
    nome_emitente TEXT,
    uf_emitente TEXT,
    cnpj_remetente TEXT,
    nome_remetente TEXT,
    cnpj_destinatario TEXT,
    nome_destinatario TEXT,
    cnpj_tomador TEXT,
    nome_tomador TEXT,
    papel_empresa TEXT NOT NULL DEFAULT 'OUTRO',
    uf_inicio TEXT,
    mun_inicio TEXT,
    uf_fim TEXT,
    mun_fim TEXT,
    valor_prestacao REAL DEFAULT 0,
    valor_receber REAL DEFAULT 0,
    valor_icms REAL DEFAULT 0,
    valor_ibs REAL DEFAULT 0,
    valor_cbs REAL DEFAULT 0,
    situacao TEXT NOT NULL DEFAULT 'AUTORIZADA',
    chaves_nfe_json TEXT DEFAULT '[]',
    chaves_nfe_ocultas INTEGER NOT NULL DEFAULT 0,
    protocolo TEXT,
    documento_dfe_id INTEGER REFERENCES documentos_dfe(id),
    atualizado_em TEXT NOT NULL,
    UNIQUE(ambiente, chave_acesso)
);

CREATE TABLE IF NOT EXISTS cte_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ambiente TEXT NOT NULL CHECK (ambiente IN ('producao', 'homologacao')),
    chave_acesso TEXT NOT NULL,
    tp_evento TEXT NOT NULL,
    sequencia INTEGER DEFAULT 1,
    data_evento TEXT,
    descricao TEXT,
    justificativa TEXT,
    protocolo TEXT,
    aplicado INTEGER NOT NULL DEFAULT 0,
    documento_dfe_id INTEGER REFERENCES documentos_dfe(id)
);

CREATE INDEX IF NOT EXISTS idx_cte_emissao ON cte_notas(ambiente, data_emissao);
CREATE INDEX IF NOT EXISTS idx_cte_emitente ON cte_notas(cnpj_emitente);
CREATE INDEX IF NOT EXISTS idx_cte_papel ON cte_notas(ambiente, papel_empresa);
CREATE INDEX IF NOT EXISTS idx_cte_situacao ON cte_notas(ambiente, situacao);
CREATE INDEX IF NOT EXISTS idx_cte_eventos_chave ON cte_eventos(ambiente, chave_acesso);

PRAGMA foreign_keys = ON;
"""


def _migrar_004(conn: sqlite3.Connection) -> None:
    conn.executescript(SQL_MIGRACAO_004)


def _migrar_005(conn: sqlite3.Connection) -> None:
    cols_u = {r["name"] for r in conn.execute("PRAGMA table_info(usuarios)").fetchall()}
    if "selo_hmac" not in cols_u:
        conn.execute("ALTER TABLE usuarios ADD COLUMN selo_hmac TEXT")

    cols_c = {r["name"] for r in conn.execute("PRAGMA table_info(configuracoes)").fetchall()}
    if "selo_hmac" not in cols_c:
        conn.execute("ALTER TABLE configuracoes ADD COLUMN selo_hmac TEXT")

    # Sela todos os usuários existentes com HMAC-SHA256 da máquina
    for r in conn.execute(
        "SELECT id, usuario, nome, senha_hash, is_admin, ativo, permissoes FROM usuarios"
    ).fetchall():
        selo = selar_usuario(
            usuario=str(r["usuario"]),
            nome=str(r["nome"]),
            senha_hash=str(r["senha_hash"]),
            is_admin=bool(r["is_admin"]),
            ativo=bool(r["ativo"]),
            permissoes_json=str(r["permissoes"] or "{}"),
        )
        conn.execute("UPDATE usuarios SET selo_hmac = ? WHERE id = ?", (selo, int(r["id"])))

    # Sela configurações críticas já existentes (ex.: id_validador)
    for r in conn.execute("SELECT chave, valor FROM configuracoes").fetchall():
        ch = str(r["chave"])
        if ch in CHAVES_CONFIG_CRITICAS:
            selo = selar_config_critica(ch, str(r["valor"]))
            conn.execute("UPDATE configuracoes SET selo_hmac = ? WHERE chave = ?", (selo, ch))


MIGRACOES: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "estrutura_inicial", _migrar_001),
    (2, "usuarios_e_permissoes", _migrar_002),
    (3, "suporte_nfe_multidocumento", _migrar_003),
    (4, "suporte_cte", _migrar_004),
    (5, "seguranca_integridade", _migrar_005),
]


def executar_migracoes(caminho_banco: Path | None = None) -> list[int]:
    """Executa todas as migrações pendentes em ordem (fazendo backup automático antes de migrar banco existente)."""
    aplicadas_agora: list[int] = []

    # Verifica se há migrações pendentes em um banco já existente para fazer backup preventivo
    banco_real = caminho_banco
    if banco_real is not None and banco_real.exists() and banco_real.stat().st_size > 0:
        with obter_conexao(banco_real) as conn_check:
            tem_tabela = conn_check.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            existentes_check = (
                {int(r["versao"]) for r in conn_check.execute("SELECT versao FROM schema_migrations").fetchall()}
                if tem_tabela
                else set()
            )
        pendentes = [v for v, _, _ in MIGRACOES if v not in existentes_check]
        if pendentes and existentes_check:
            try:
                criar_backup_banco(banco_real, banco_real.parent / "backups")
            except Exception:
                pass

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
