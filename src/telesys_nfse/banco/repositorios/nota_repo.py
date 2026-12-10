"""Repositório de consulta, filtros, paginação, totalizadores e detalhes de notas fiscais."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.seguranca.cofre_local import decifrar_xml
from telesys_nfse.xml.parser_nfse import ErroParserXML, extrair_detalhes_completos_nfse

COLUNAS_ORDENACAO: dict[str, str] = {
    "competencia": "competencia",
    "data_emissao": "data_emissao",
    "numero": "CAST(numero AS INTEGER)",
    "nome_prestador": "nome_prestador",
    "municipio": "municipio",
    "valor_servicos": "valor_servicos",
    "valor_iss": "valor_iss",
    "valor_retencoes": "valor_retencoes",
    "valor_liquido": "valor_liquido",
    "situacao": "situacao",
}


@dataclass
class FiltroNotas:
    ambiente: str = "producao_restrita"
    visao: str = "recebidas"  # recebidas | emitidas | todas
    tipo_data: str = "competencia"  # competencia | emissao
    mes_ano: str | None = None  # YYYY-MM
    data_inicio: str | None = None  # YYYY-MM-DD
    data_fim: str | None = None  # YYYY-MM-DD
    busca: str | None = None  # Busca unificada: prestador, CNPJ, número ou chave
    prestador: str | None = None
    numero: str | None = None
    chave_acesso: str | None = None
    municipio: str | None = None
    valor_min: float | None = None
    valor_max: float | None = None
    situacao: str | None = None
    iss_retido: str | None = None  # sim | nao | todos
    ordenar_por: str = "competencia"
    direcao: str = "desc"
    pagina: int = 1
    por_pagina: int = 25


def _montar_clausula_where(filtro: FiltroNotas) -> tuple[str, list[Any]]:
    clausulas = ["ambiente = ?"]
    params: list[Any] = [filtro.ambiente]

    visao = (filtro.visao or "recebidas").lower()
    if visao == "recebidas":
        clausulas.append("papel_empresa IN ('TOMADORA', 'INTERMEDIARIA')")
    elif visao == "emitidas":
        clausulas.append("papel_empresa = 'EMITENTE'")

    coluna_data = "substr(data_emissao, 1, 10)" if filtro.tipo_data == "emissao" else "substr(competencia, 1, 10)"

    if filtro.mes_ano and len(filtro.mes_ano.strip()) == 7:
        clausulas.append(f"substr({coluna_data}, 1, 7) = ?")
        params.append(filtro.mes_ano.strip())

    if filtro.data_inicio:
        clausulas.append(f"{coluna_data} >= ?")
        params.append(filtro.data_inicio.strip()[:10])

    if filtro.data_fim:
        clausulas.append(f"{coluna_data} <= ?")
        params.append(filtro.data_fim.strip()[:10])

    if filtro.busca and filtro.busca.strip():
        termo = filtro.busca.strip()
        termo_norm = normalizar_cnpj(termo)
        sub = [
            "UPPER(COALESCE(nome_prestador, '')) LIKE ?",
            "COALESCE(numero, '') LIKE ?",
            "COALESCE(chave_acesso, '') LIKE ?",
        ]
        params.extend([f"%{termo.upper()}%", f"%{termo}%", f"%{termo}%"])
        if termo_norm:
            sub.append("COALESCE(cnpj_prestador, '') LIKE ?")
            params.append(f"%{termo_norm}%")
        clausulas.append("(" + " OR ".join(sub) + ")")

    if filtro.prestador and filtro.prestador.strip():
        termo = filtro.prestador.strip()
        termo_cnpj = normalizar_cnpj(termo)
        if termo_cnpj:
            clausulas.append("(UPPER(COALESCE(nome_prestador, '')) LIKE ? OR COALESCE(cnpj_prestador, '') LIKE ?)")
            params.extend([f"%{termo.upper()}%", f"%{termo_cnpj}%"])
        else:
            clausulas.append("UPPER(COALESCE(nome_prestador, '')) LIKE ?")
            params.append(f"%{termo.upper()}%")

    if filtro.numero and filtro.numero.strip():
        clausulas.append("COALESCE(numero, '') LIKE ?")
        params.append(f"%{filtro.numero.strip()}%")

    if filtro.chave_acesso and filtro.chave_acesso.strip():
        clausulas.append("COALESCE(chave_acesso, '') LIKE ?")
        params.append(f"%{filtro.chave_acesso.strip()}%")

    if filtro.municipio and filtro.municipio.strip():
        termo_mun = filtro.municipio.strip().upper()
        clausulas.append("(UPPER(COALESCE(municipio, '')) LIKE ? OR COALESCE(codigo_municipio, '') LIKE ?)")
        params.extend([f"%{termo_mun}%", f"%{termo_mun}%"])

    if filtro.valor_min is not None:
        clausulas.append("valor_servicos >= ?")
        params.append(float(filtro.valor_min))

    if filtro.valor_max is not None:
        clausulas.append("valor_servicos <= ?")
        params.append(float(filtro.valor_max))

    if filtro.situacao and filtro.situacao.strip().upper() not in ("", "TODAS"):
        clausulas.append("situacao = ?")
        params.append(filtro.situacao.strip().upper())

    iss_ret = (filtro.iss_retido or "").strip().lower()
    if iss_ret == "sim":
        clausulas.append("iss_retido = 1")
    elif iss_ret == "nao":
        clausulas.append("iss_retido = 0")

    return " AND ".join(clausulas), params


def _formatar_linha_nota(row) -> dict:
    item = dict(row)
    item["iss_retido"] = bool(item.get("iss_retido"))
    cnpj_p = item.get("cnpj_prestador") or ""
    cnpj_t = item.get("cnpj_tomador") or ""
    item["cnpj_prestador_formatado"] = formatar_cnpj(cnpj_p) if len(cnpj_p) == 14 else cnpj_p
    item["cnpj_tomador_formatado"] = formatar_cnpj(cnpj_t) if len(cnpj_t) == 14 else cnpj_t
    return item


def consultar_notas(
    filtro: FiltroNotas,
    caminho_banco: Path | None = None,
) -> dict:
    """Consulta notas paginadas com totalizadores do filtro completo."""
    where_sql, params = _montar_clausula_where(filtro)
    col_ordem = COLUNAS_ORDENACAO.get(filtro.ordenar_por, "competencia")
    dir_ordem = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"

    pagina = max(1, int(filtro.pagina))
    por_pagina = max(1, min(200, int(filtro.por_pagina)))
    offset = (pagina - 1) * por_pagina

    with obter_conexao(caminho_banco) as conn:
        totais_row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_servicos), 0) AS valor_servicos,
                COALESCE(SUM(valor_iss), 0) AS valor_iss,
                COALESCE(SUM(valor_retencoes), 0) AS valor_retencoes,
                COALESCE(SUM(valor_liquido), 0) AS valor_liquido,
                COALESCE(SUM(valor_ibs), 0) AS valor_ibs,
                COALESCE(SUM(valor_cbs), 0) AS valor_cbs
            FROM notas_fiscais
            WHERE {where_sql}
            """,
            params,
        ).fetchone()

        rows = conn.execute(
            f"""
            SELECT
                id, ambiente, chave_acesso, numero, serie, data_emissao, competencia,
                cnpj_prestador, nome_prestador, cnpj_tomador, nome_tomador,
                cnpj_intermediario, nome_intermediario, papel_empresa,
                codigo_municipio, municipio, uf,
                valor_servicos, valor_iss, iss_retido, valor_retencoes,
                valor_liquido, valor_ibs, valor_cbs, situacao,
                chave_substituta, chave_substituida
            FROM notas_fiscais
            WHERE {where_sql}
            ORDER BY {col_ordem} {dir_ordem}, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, por_pagina, offset],
        ).fetchall()

    quantidade = int(totais_row["quantidade"])
    total_paginas = max(1, (quantidade + por_pagina - 1) // por_pagina)

    return {
        "itens": [_formatar_linha_nota(r) for r in rows],
        "paginacao": {
            "pagina": pagina,
            "por_pagina": por_pagina,
            "total_registros": quantidade,
            "total_paginas": total_paginas,
        },
        "totalizadores": {
            "quantidade": quantidade,
            "valor_servicos": round(float(totais_row["valor_servicos"]), 2),
            "valor_iss": round(float(totais_row["valor_iss"]), 2),
            "valor_retencoes": round(float(totais_row["valor_retencoes"]), 2),
            "valor_liquido": round(float(totais_row["valor_liquido"]), 2),
            "valor_ibs": round(float(totais_row["valor_ibs"]), 2),
            "valor_cbs": round(float(totais_row["valor_cbs"]), 2),
        },
    }


def listar_ids_filtrados(
    filtro: FiltroNotas,
    caminho_banco: Path | None = None,
) -> list[int]:
    """Retorna todos os IDs de notas que atendem ao filtro (todas as páginas)."""
    where_sql, params = _montar_clausula_where(filtro)
    col_ordem = COLUNAS_ORDENACAO.get(filtro.ordenar_por, "competencia")
    dir_ordem = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"

    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT id
            FROM notas_fiscais
            WHERE {where_sql}
            ORDER BY {col_ordem} {dir_ordem}, id DESC
            """,
            params,
        ).fetchall()
    return [int(r["id"]) for r in rows]


def obter_nota_detalhada(nota_id: int, caminho_banco: Path | None = None) -> dict | None:
    """Retorna todos os dados da nota (extraídos do XML original) e seus eventos vinculados."""
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT n.*, d.xml_original
            FROM notas_fiscais n
            LEFT JOIN documentos_dfe d ON d.id = n.documento_dfe_id
            WHERE n.id = ?
            """,
            (int(nota_id),),
        ).fetchone()
        if not row:
            return None

        eventos = conn.execute(
            """
            SELECT id, tipo_evento, sequencia, data_evento, descricao, protocolo
            FROM eventos_nota
            WHERE ambiente = ? AND chave_acesso = ?
            ORDER BY id ASC
            """,
            (row["ambiente"], row["chave_acesso"]),
        ).fetchall()

    nota_dict = _formatar_linha_nota(row)
    xml_original = decifrar_xml(nota_dict.pop("xml_original", "") or "")
    detalhes_xml = None
    if xml_original:
        try:
            detalhes_xml = extrair_detalhes_completos_nfse(xml_original)
        except ErroParserXML:
            detalhes_xml = None

    return {
        "nota": nota_dict,
        "detalhes_xml": detalhes_xml,
        "eventos": [dict(e) for e in eventos],
        "xml_original": xml_original,
    }


def obter_resumo_anual(
    *,
    ambiente: str,
    ano: int,
    visao: str = "recebidas",
    tipo_data: str = "competencia",
    situacao: str | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Retorna os totais mensais reais (Jan..Dez) para a régua de meses e resumo do painel."""
    coluna_data = "substr(data_emissao, 1, 10)" if tipo_data == "emissao" else "substr(competencia, 1, 10)"

    clausulas_base = ["ambiente = ?"]
    params_base: list[Any] = [ambiente]

    v = (visao or "recebidas").lower()
    if v == "recebidas":
        clausulas_base.append("papel_empresa IN ('TOMADORA', 'INTERMEDIARIA')")
    elif v == "emitidas":
        clausulas_base.append("papel_empresa = 'EMITENTE'")

    if situacao and situacao.strip().upper() not in ("", "TODAS"):
        clausulas_base.append("situacao = ?")
        params_base.append(situacao.strip().upper())

    where_base = " AND ".join(clausulas_base)
    where_ano = f"{where_base} AND substr({coluna_data}, 1, 4) = ?"
    params_ano = [*params_base, f"{int(ano):04d}"]

    with obter_conexao(caminho_banco) as conn:
        rows_meses = conn.execute(
            f"""
            SELECT
                CAST(substr({coluna_data}, 6, 2) AS INTEGER) AS mes,
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_servicos), 0) AS valor_servicos,
                COALESCE(SUM(valor_iss), 0) AS valor_iss,
                COALESCE(SUM(valor_retencoes), 0) AS valor_retencoes,
                COALESCE(SUM(valor_liquido), 0) AS valor_liquido
            FROM notas_fiscais
            WHERE {where_ano}
            GROUP BY mes
            """,
            params_ano,
        ).fetchall()

        rows_anos = conn.execute(
            f"""
            SELECT DISTINCT CAST(substr({coluna_data}, 1, 4) AS INTEGER) AS ano
            FROM notas_fiscais
            WHERE {where_base} AND length({coluna_data}) >= 4
            ORDER BY ano DESC
            """,
            params_base,
        ).fetchall()

        rows_prest = conn.execute(
            f"""
            SELECT
                COALESCE(cnpj_prestador, '') AS cnpj,
                COALESCE(nome_prestador, 'Sem identificação') AS nome,
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_servicos), 0) AS valor_servicos,
                COALESCE(SUM(valor_liquido), 0) AS valor_liquido
            FROM notas_fiscais
            WHERE {where_ano}
            GROUP BY cnpj_prestador, nome_prestador
            ORDER BY valor_servicos DESC
            LIMIT 6
            """,
            params_ano,
        ).fetchall()

    por_mes = {int(r["mes"]): dict(r) for r in rows_meses if r["mes"] is not None}
    meses = []
    for m in range(1, 13):
        item = por_mes.get(m)
        meses.append(
            {
                "mes": m,
                "mes_ano": f"{int(ano):04d}-{m:02d}",
                "quantidade": int(item["quantidade"]) if item else 0,
                "valor_servicos": round(float(item["valor_servicos"]), 2) if item else 0.0,
                "valor_iss": round(float(item["valor_iss"]), 2) if item else 0.0,
                "valor_retencoes": round(float(item["valor_retencoes"]), 2) if item else 0.0,
                "valor_liquido": round(float(item["valor_liquido"]), 2) if item else 0.0,
            }
        )

    anos_set = {int(r["ano"]) for r in rows_anos if r["ano"] and int(r["ano"]) > 1990}
    anos_set.add(int(ano))
    anos_disponiveis = sorted(anos_set, reverse=True)

    prestadores = []
    for r in rows_prest:
        cnpj = str(r["cnpj"] or "")
        prestadores.append(
            {
                "cnpj": cnpj,
                "cnpj_formatado": formatar_cnpj(cnpj) if len(cnpj) == 14 else cnpj,
                "nome": str(r["nome"] or "-"),
                "quantidade": int(r["quantidade"]),
                "valor_servicos": round(float(r["valor_servicos"]), 2),
                "valor_liquido": round(float(r["valor_liquido"]), 2),
            }
        )

    return {
        "ambiente": ambiente,
        "ano": int(ano),
        "anos_disponiveis": anos_disponiveis,
        "meses": meses,
        "maiores_prestadores": prestadores,
    }
