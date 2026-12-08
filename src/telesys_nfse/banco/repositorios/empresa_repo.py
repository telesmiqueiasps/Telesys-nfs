"""Repositório de empresas (matriz e filiais) com suporte a CNPJ alfanumérico."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao

# CNPJ alfanumérico (12 posições A-Z/0-9 + 2 dígitos verificadores numéricos)
REGEX_CNPJ_ALFANUMERICO = re.compile(r"^[A-Z0-9]{12}[0-9]{2}$")


def normalizar_cnpj(cnpj: str) -> str:
    """Remove pontuação/espaços e padroniza o CNPJ em maiúsculas (TEXTO)."""
    limpo = re.sub(r"[^A-Za-z0-9]", "", (cnpj or "").strip().upper())
    return limpo


def validar_formato_cnpj(cnpj: str) -> str:
    """Valida o formato do CNPJ (numérico ou alfanumérico) e retorna normalizado."""
    limpo = normalizar_cnpj(cnpj)
    if not REGEX_CNPJ_ALFANUMERICO.match(limpo):
        raise ValueError(
            "CNPJ inválido. Informe 14 caracteres (12 alfanuméricos + 2 dígitos verificadores)."
        )
    return limpo


def formatar_cnpj(cnpj: str) -> str:
    """Formata CNPJ de 14 caracteres no padrão XX.XXX.XXX/XXXX-XX."""
    limpo = normalizar_cnpj(cnpj)
    if len(limpo) != 14:
        return limpo
    return f"{limpo[0:2]}.{limpo[2:5]}.{limpo[5:8]}/{limpo[8:12]}-{limpo[12:14]}"


def extrair_raiz_cnpj(cnpj: str) -> str:
    """Retorna os 8 primeiros caracteres (raiz do CNPJ, compartilhada por matriz e filiais)."""
    limpo = validar_formato_cnpj(cnpj)
    return limpo[:8]


def listar_empresas(caminho_banco: Path | None = None) -> list[dict]:
    """Lista todas as empresas cadastradas (matriz primeiro, depois filiais)."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, cnpj, raiz_cnpj, razao_social, tipo, ativo, criado_em, atualizado_em
            FROM empresas
            ORDER BY CASE WHEN tipo = 'MATRIZ' THEN 0 ELSE 1 END, cnpj ASC
            """
        ).fetchall()
        resultado = []
        for r in rows:
            item = dict(r)
            item["ativo"] = bool(item["ativo"])
            item["cnpj_formatado"] = formatar_cnpj(item["cnpj"])
            resultado.append(item)
        return resultado


def cadastrar_ou_atualizar_empresa(
    cnpj: str,
    razao_social: str = "",
    tipo: str = "FILIAL",
    ativo: bool = True,
    raiz_esperada: str | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Cadastra ou atualiza uma empresa (matriz ou filial), validando a raiz quando informada."""
    cnpj_limpo = validar_formato_cnpj(cnpj)
    raiz = cnpj_limpo[:8]
    tipo_norm = tipo.strip().upper()
    if tipo_norm not in ("MATRIZ", "FILIAL"):
        raise ValueError("Tipo de empresa inválido. Use 'MATRIZ' ou 'FILIAL'.")

    if raiz_esperada and raiz != raiz_esperada.upper():
        raise ValueError(
            f"O CNPJ {formatar_cnpj(cnpj_limpo)} não pertence à mesma raiz do certificado ({raiz_esperada})."
        )

    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            INSERT INTO empresas (cnpj, raiz_cnpj, razao_social, tipo, ativo, criado_em, atualizado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cnpj) DO UPDATE SET
                razao_social = CASE
                    WHEN excluded.razao_social <> '' THEN excluded.razao_social
                    ELSE empresas.razao_social
                END,
                tipo = excluded.tipo,
                ativo = excluded.ativo,
                atualizado_em = excluded.atualizado_em
            """,
            (cnpj_limpo, raiz, razao_social.strip(), tipo_norm, 1 if ativo else 0, agora, agora),
        )
        row = conn.execute(
            "SELECT id, cnpj, raiz_cnpj, razao_social, tipo, ativo, criado_em, atualizado_em FROM empresas WHERE cnpj = ?",
            (cnpj_limpo,),
        ).fetchone()
        item = dict(row)
        item["ativo"] = bool(item["ativo"])
        item["cnpj_formatado"] = formatar_cnpj(item["cnpj"])
        return item


def remover_empresa(empresa_id: int, caminho_banco: Path | None = None) -> bool:
    """Remove uma empresa pelo ID."""
    with obter_conexao(caminho_banco) as conn:
        cur = conn.execute("DELETE FROM empresas WHERE id = ?", (empresa_id,))
        return cur.rowcount > 0
