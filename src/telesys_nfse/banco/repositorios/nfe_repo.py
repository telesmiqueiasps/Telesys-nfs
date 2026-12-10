"""Repositório de sincronização e controle de NSU/consumo indevido para NF-e (modelo 55)."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.seguranca.cofre_local import cifrar_xml, decifrar_xml
from telesys_nfse.nfe.parser_nfe import (
    EVENTOS_CANCELAMENTO_NFE,
    MAPA_EVENTO_MANIFESTACAO,
    ErroParserNFe,
    detectar_tipo_xml_nfe,
    extrair_detalhes_completos_nfe,
    parsear_evento_nfe,
    parsear_nfe_completa,
    parsear_resumo_nfe,
)


@dataclass
class DocumentoNFePronto:
    """Documento docZip descompactado do NFeDistribuicaoDFe, pronto para gravação atômica."""

    nsu: int
    schema_xml: str
    conteudo_tipo: str  # RESUMO | COMPLETA | EVENTO | OUTRO
    xml_original: str
    chave_acesso: str | None = None
    tipo_evento: str | None = None


def _hash_xml(xml_original: str) -> str:
    return hashlib.sha256(xml_original.encode("utf-8")).hexdigest()


def _enriquecer_cursor_trava(cursor: dict, agora_utc: datetime | None = None) -> dict:
    agora = agora_utc or datetime.now(timezone.utc)
    prox_str = cursor.get("proxima_consulta_em")
    bloqueado = False
    segundos_restantes = 0

    if prox_str:
        try:
            dt_prox = datetime.fromisoformat(str(prox_str))
            if dt_prox.tzinfo is None:
                dt_prox = dt_prox.replace(tzinfo=timezone.utc)
            delta = (dt_prox - agora).total_seconds()
            if delta > 0:
                bloqueado = True
                segundos_restantes = int(delta)
        except ValueError:
            pass

    cursor["bloqueado_consumo_indevido"] = bloqueado
    cursor["segundos_restantes"] = segundos_restantes
    return cursor


def obter_cursor_nfe(
    ambiente: str,
    cnpj_consulta: str,
    caminho_banco: Path | None = None,
    *,
    agora_utc: datetime | None = None,
) -> dict:
    """Retorna o cursor NSU da NF-e e o estado da trava persistida de consumo indevido."""
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                   ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            FROM controle_nsu
            WHERE tipo_servico = 'NFE' AND ambiente = ? AND cnpj_consulta = ?
            """,
            (ambiente, cnpj_consulta),
        ).fetchone()

    if not row:
        base = {
            "ambiente": ambiente,
            "cnpj_consulta": cnpj_consulta,
            "ultimo_nsu": 0,
            "max_nsu": 0,
            "ultima_sincronizacao": None,
            "proxima_consulta_em": None,
            "ultimo_cstat": None,
        }
    else:
        base = dict(row)

    return _enriquecer_cursor_trava(base, agora_utc=agora_utc)


def listar_cursores_nfe(
    ambiente: str | None = None,
    caminho_banco: Path | None = None,
) -> list[dict]:
    """Lista cursores NSU da NF-e com status de bloqueio calculado."""
    with obter_conexao(caminho_banco) as conn:
        if ambiente:
            rows = conn.execute(
                """
                SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                       ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
                FROM controle_nsu
                WHERE tipo_servico = 'NFE' AND ambiente = ?
                ORDER BY cnpj_consulta ASC
                """,
                (ambiente,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                       ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
                FROM controle_nsu
                WHERE tipo_servico = 'NFE'
                ORDER BY ambiente ASC, cnpj_consulta ASC
                """
            ).fetchall()
    return [_enriquecer_cursor_trava(dict(r)) for r in rows]


def salvar_estado_cursor_nfe(
    *,
    ambiente: str,
    cnpj_consulta: str,
    ultimo_nsu: int | None = None,
    max_nsu: int | None = None,
    proxima_consulta_em: str | None = None,
    ultimo_cstat: str | None = None,
    permitir_reduzir_nsu: bool = False,
    caminho_banco: Path | None = None,
) -> dict:
    """Atualiza cursor e/ou trava de consumo indevido da NF-e de forma persistente."""
    agora = datetime.now(timezone.utc).isoformat()
    atual = obter_cursor_nfe(ambiente, cnpj_consulta, caminho_banco)

    if ultimo_nsu is None:
        nsu_final = int(atual["ultimo_nsu"])
    elif permitir_reduzir_nsu:
        nsu_final = max(0, int(ultimo_nsu))
    else:
        nsu_final = max(int(atual["ultimo_nsu"]), int(ultimo_nsu))

    if max_nsu is None:
        max_final = max(int(atual["max_nsu"]), nsu_final)
    elif permitir_reduzir_nsu:
        max_final = max(0, int(max_nsu))
    else:
        max_final = max(int(atual["max_nsu"]), int(max_nsu))

    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            INSERT INTO controle_nsu (
                tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            )
            VALUES ('NFE', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tipo_servico, ambiente, cnpj_consulta) DO UPDATE SET
                ultimo_nsu = excluded.ultimo_nsu,
                max_nsu = excluded.max_nsu,
                ultima_sincronizacao = excluded.ultima_sincronizacao,
                proxima_consulta_em = excluded.proxima_consulta_em,
                ultimo_cstat = excluded.ultimo_cstat
            """,
            (
                ambiente,
                cnpj_consulta,
                nsu_final,
                max_final,
                agora,
                proxima_consulta_em,
                ultimo_cstat,
            ),
        )
    return obter_cursor_nfe(ambiente, cnpj_consulta, caminho_banco)


def _aplicar_eventos_nfe_pendentes(
    conn: sqlite3.Connection,
    ambiente: str,
    chave_acesso: str,
    agora: str,
) -> int:
    eventos = conn.execute(
        """
        SELECT id, tp_evento
        FROM nfe_eventos
        WHERE ambiente = ? AND chave_acesso = ? AND aplicado = 0
        ORDER BY id ASC
        """,
        (ambiente, chave_acesso),
    ).fetchall()

    aplicados = 0
    for ev in eventos:
        tp = str(ev["tp_evento"] or "")
        if tp in EVENTOS_CANCELAMENTO_NFE:
            conn.execute(
                """
                UPDATE nfe_notas
                SET situacao = 'CANCELADA', atualizado_em = ?
                WHERE ambiente = ? AND chave_acesso = ?
                """,
                (agora, ambiente, chave_acesso),
            )
        elif tp in MAPA_EVENTO_MANIFESTACAO:
            conn.execute(
                """
                UPDATE nfe_notas
                SET status_manifestacao = ?, atualizado_em = ?
                WHERE ambiente = ? AND chave_acesso = ?
                """,
                (MAPA_EVENTO_MANIFESTACAO[tp], agora, ambiente, chave_acesso),
            )
        conn.execute("UPDATE nfe_eventos SET aplicado = 1 WHERE id = ?", (ev["id"],))
        aplicados += 1
    return aplicados


def indexar_xml_nfe_na_conexao(
    conn: sqlite3.Connection,
    *,
    ambiente: str,
    xml_original: str,
    doc_dfe_id: int | None,
    agora: str,
) -> tuple[str, str]:
    """Indexa um XML de NF-e (RESUMO, COMPLETA ou EVENTO) em nfe_notas/nfe_eventos.

    Retorna (tipo_indexado, chave_acesso).
    """
    tipo = detectar_tipo_xml_nfe(xml_original)
    if tipo == "RESUMO":
        try:
            d = parsear_resumo_nfe(xml_original)
        except ErroParserNFe:
            return "IGNORAR", ""
        conn.execute(
            """
            INSERT INTO nfe_notas (
                ambiente, chave_acesso, numero, serie, data_emissao,
                cnpj_emitente, nome_emitente, uf_emitente,
                cnpj_destinatario, nome_destinatario, tp_nf,
                valor_total, situacao, tem_xml_completo, protocolo,
                resumo_dfe_id, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, '', '', '', ?, ?, ?, 0, ?, ?, ?)
            ON CONFLICT(ambiente, chave_acesso) DO UPDATE SET
                resumo_dfe_id = COALESCE(excluded.resumo_dfe_id, nfe_notas.resumo_dfe_id),
                situacao = CASE
                    WHEN excluded.situacao = 'CANCELADA' THEN 'CANCELADA'
                    ELSE nfe_notas.situacao
                END,
                atualizado_em = excluded.atualizado_em
            """,
            (
                ambiente,
                d.chave_acesso,
                d.numero,
                d.serie,
                d.data_emissao,
                d.cnpj_emitente,
                d.nome_emitente,
                d.tp_nf,
                d.valor_total,
                d.situacao,
                d.protocolo,
                doc_dfe_id,
                agora,
            ),
        )
        _aplicar_eventos_nfe_pendentes(conn, ambiente, d.chave_acesso, agora)
        return "RESUMO", d.chave_acesso

    if tipo == "COMPLETA":
        try:
            d = parsear_nfe_completa(xml_original)
        except ErroParserNFe:
            return "IGNORAR", ""
        conn.execute(
            """
            INSERT INTO nfe_notas (
                ambiente, chave_acesso, numero, serie, data_emissao,
                cnpj_emitente, nome_emitente, uf_emitente,
                cnpj_destinatario, nome_destinatario, tp_nf,
                valor_total, valor_icms, valor_ipi, valor_ibs, valor_cbs,
                situacao, tem_xml_completo, aguardando_xml, protocolo,
                completo_dfe_id, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
            ON CONFLICT(ambiente, chave_acesso) DO UPDATE SET
                numero = excluded.numero,
                serie = excluded.serie,
                data_emissao = excluded.data_emissao,
                cnpj_emitente = excluded.cnpj_emitente,
                nome_emitente = excluded.nome_emitente,
                uf_emitente = excluded.uf_emitente,
                cnpj_destinatario = excluded.cnpj_destinatario,
                nome_destinatario = excluded.nome_destinatario,
                tp_nf = excluded.tp_nf,
                valor_total = excluded.valor_total,
                valor_icms = excluded.valor_icms,
                valor_ipi = excluded.valor_ipi,
                valor_ibs = excluded.valor_ibs,
                valor_cbs = excluded.valor_cbs,
                situacao = CASE
                    WHEN nfe_notas.situacao = 'CANCELADA' THEN 'CANCELADA'
                    ELSE excluded.situacao
                END,
                tem_xml_completo = 1,
                aguardando_xml = 0,
                protocolo = COALESCE(NULLIF(excluded.protocolo, ''), nfe_notas.protocolo),
                completo_dfe_id = COALESCE(excluded.completo_dfe_id, nfe_notas.completo_dfe_id),
                atualizado_em = excluded.atualizado_em
            """,
            (
                ambiente,
                d.chave_acesso,
                d.numero,
                d.serie,
                d.data_emissao,
                d.cnpj_emitente,
                d.nome_emitente,
                d.uf_emitente,
                d.cnpj_destinatario,
                d.nome_destinatario,
                d.tp_nf,
                d.valor_total,
                d.valor_icms,
                d.valor_ipi,
                d.valor_ibs,
                d.valor_cbs,
                d.situacao,
                d.protocolo,
                doc_dfe_id,
                agora,
            ),
        )
        _aplicar_eventos_nfe_pendentes(conn, ambiente, d.chave_acesso, agora)
        return "COMPLETA", d.chave_acesso

    if tipo == "EVENTO":
        try:
            ev = parsear_evento_nfe(xml_original)
        except ErroParserNFe:
            return "IGNORAR", ""
        if not ev.chave_acesso or not ev.tp_evento:
            return "IGNORAR", ""
        conn.execute(
            """
            INSERT OR IGNORE INTO nfe_eventos (
                ambiente, chave_acesso, tp_evento, sequencia, c_orgao,
                data_evento, descricao, justificativa, protocolo,
                documento_dfe_id, aplicado, criado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                ambiente,
                ev.chave_acesso,
                ev.tp_evento,
                ev.sequencia,
                ev.c_orgao,
                ev.data_evento,
                ev.descricao,
                ev.justificativa,
                ev.protocolo,
                doc_dfe_id,
                agora,
            ),
        )
        existe_nota = conn.execute(
            "SELECT 1 FROM nfe_notas WHERE ambiente = ? AND chave_acesso = ?",
            (ambiente, ev.chave_acesso),
        ).fetchone()
        if existe_nota:
            _aplicar_eventos_nfe_pendentes(conn, ambiente, ev.chave_acesso, agora)
        return "EVENTO", ev.chave_acesso

    return "IGNORAR", ""


def gravar_lote_nfe_atomico(
    *,
    ambiente: str,
    cnpj_consulta: str,
    documentos: list[DocumentoNFePronto],
    novo_ult_nsu: int,
    novo_max_nsu: int,
    cstat: str,
    proxima_consulta_em: str | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Grava todos os docZip descompactados, indexa notas/eventos e atualiza o NSU na MESMA transação."""
    agora = datetime.now(timezone.utc).isoformat()
    docs_inseridos = 0
    notas_processadas = 0
    eventos_processados = 0

    with obter_conexao(caminho_banco) as conn:
        for doc in documentos:
            xml_hash = _hash_xml(doc.xml_original)
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO documentos_dfe (
                    tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso,
                    tipo_documento, tipo_evento, schema_xml, conteudo_tipo,
                    xml_original, hash_xml, data_recebimento
                )
                VALUES ('NFE', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ambiente,
                    cnpj_consulta,
                    int(doc.nsu),
                    doc.chave_acesso,
                    doc.conteudo_tipo,
                    doc.tipo_evento,
                    doc.schema_xml,
                    doc.conteudo_tipo,
                    cifrar_xml(doc.xml_original),
                    xml_hash,
                    agora,
                ),
            )
            if cur.rowcount > 0:
                docs_inseridos += 1
                doc_dfe_id = int(cur.lastrowid)
            else:
                row_ex = conn.execute(
                    """
                    SELECT id FROM documentos_dfe
                    WHERE tipo_servico = 'NFE' AND ambiente = ? AND cnpj_consulta = ? AND nsu = ?
                    """,
                    (ambiente, cnpj_consulta, int(doc.nsu)),
                ).fetchone()
                doc_dfe_id = int(row_ex["id"]) if row_ex else None

            tipo_idx, chave_idx = indexar_xml_nfe_na_conexao(
                conn,
                ambiente=ambiente,
                xml_original=doc.xml_original,
                doc_dfe_id=doc_dfe_id,
                agora=agora,
            )
            if chave_idx and doc_dfe_id:
                conn.execute(
                    "UPDATE documentos_dfe SET chave_acesso = COALESCE(chave_acesso, ?) WHERE id = ?",
                    (chave_idx, doc_dfe_id),
                )
            if tipo_idx in ("RESUMO", "COMPLETA"):
                notas_processadas += 1
            elif tipo_idx == "EVENTO":
                eventos_processados += 1

        conn.execute(
            """
            INSERT INTO controle_nsu (
                tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            )
            VALUES ('NFE', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tipo_servico, ambiente, cnpj_consulta) DO UPDATE SET
                ultimo_nsu = MAX(controle_nsu.ultimo_nsu, excluded.ultimo_nsu),
                max_nsu = MAX(controle_nsu.max_nsu, excluded.max_nsu),
                ultima_sincronizacao = excluded.ultima_sincronizacao,
                proxima_consulta_em = excluded.proxima_consulta_em,
                ultimo_cstat = excluded.ultimo_cstat
            """,
            (
                ambiente,
                cnpj_consulta,
                int(novo_ult_nsu),
                int(novo_max_nsu),
                agora,
                proxima_consulta_em,
                cstat,
            ),
        )

    return {
        "documentos_inseridos": docs_inseridos,
        "notas_processadas": notas_processadas,
        "eventos_processados": eventos_processados,
        "ultimo_nsu": int(novo_ult_nsu),
        "max_nsu": int(novo_max_nsu),
        "proxima_consulta_em": proxima_consulta_em,
    }


def iniciar_log_sync_nfe(
    *,
    ambiente: str,
    cnpj_consulta: str,
    nsu_inicial: int,
    caminho_banco: Path | None = None,
) -> int:
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        cur = conn.execute(
            """
            INSERT INTO log_sincronizacao (
                tipo_servico, ambiente, cnpj_consulta, inicio_em, nsu_inicial, nsu_final,
                documentos_baixados, notas_inseridas, eventos_processados, status, mensagem
            )
            VALUES ('NFE', ?, ?, ?, ?, ?, 0, 0, 0, 'EM_ANDAMENTO', 'Sincronização NF-e iniciada.')
            """,
            (ambiente, cnpj_consulta, agora, int(nsu_inicial), int(nsu_inicial)),
        )
        return int(cur.lastrowid)


def finalizar_log_sync_nfe(
    *,
    log_id: int,
    nsu_final: int,
    documentos_baixados: int,
    notas_inseridas: int,
    eventos_processados: int,
    status: str,
    mensagem: str,
    ultimo_cstat: str | None = None,
    proxima_consulta_em: str | None = None,
    caminho_banco: Path | None = None,
) -> None:
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            UPDATE log_sincronizacao
            SET fim_em = ?,
                nsu_final = ?,
                documentos_baixados = ?,
                notas_inseridas = ?,
                eventos_processados = ?,
                status = ?,
                ultimo_cstat = ?,
                proxima_consulta_em = ?,
                mensagem = ?
            WHERE id = ?
            """,
            (
                agora,
                int(nsu_final),
                int(documentos_baixados),
                int(notas_inseridas),
                int(eventos_processados),
                status,
                ultimo_cstat,
                proxima_consulta_em,
                mensagem,
                int(log_id),
            ),
        )


def listar_historico_sync_nfe(
    limite: int = 30,
    caminho_banco: Path | None = None,
) -> list[dict]:
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, ambiente, cnpj_consulta, inicio_em, fim_em,
                   nsu_inicial, nsu_final, documentos_baixados,
                   notas_inseridas, eventos_processados, status,
                   ultimo_cstat, proxima_consulta_em, mensagem
            FROM log_sincronizacao
            WHERE tipo_servico = 'NFE'
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(limite),),
        ).fetchall()
    return [dict(r) for r in rows]


# ===================== CONSULTAS, FILTROS E RESUMO ANUAL NF-e =====================

COLUNAS_ORDEM_NFE: dict[str, str] = {
    "data_emissao": "data_emissao",
    "numero": "CAST(COALESCE(numero, '0') AS INTEGER)",
    "nome_emitente": "nome_emitente",
    "uf_emitente": "uf_emitente",
    "valor_total": "valor_total",
    "situacao": "situacao",
}


@dataclass
class FiltroNFe:
    ambiente: str = "homologacao"
    visao: str = "recebidas"  # recebidas | emitidas | todas
    mes_ano: str | None = None
    data_inicio: str | None = None
    data_fim: str | None = None
    busca: str | None = None
    valor_min: float | None = None
    valor_max: float | None = None
    situacao: str | None = None  # AUTORIZADA | CANCELADA | DENEGADA | COMPLETO | RESUMO
    ordenar_por: str = "data_emissao"
    direcao: str = "desc"
    pagina: int = 1
    por_pagina: int = 25


def _obter_raiz_empresas(conn: sqlite3.Connection) -> tuple[set[str], str]:
    cnpjs = {str(r["cnpj"]) for r in conn.execute("SELECT cnpj FROM empresas").fetchall()}
    row_raiz = conn.execute("SELECT valor FROM configuracoes WHERE chave = 'cert_raiz_cnpj'").fetchone()
    raiz = str(row_raiz["valor"]) if row_raiz and row_raiz["valor"] else ""
    if not raiz and cnpjs:
        raiz = next(iter(cnpjs))[:8]
    return cnpjs, raiz


def _montar_where_nfe(conn: sqlite3.Connection, filtro: FiltroNFe) -> tuple[str, list[Any]]:
    clausulas = ["ambiente = ?"]
    params: list[Any] = [filtro.ambiente]

    visao = (filtro.visao or "recebidas").lower()
    _, raiz = _obter_raiz_empresas(conn)
    if visao == "recebidas" and raiz:
        clausulas.append("(tem_xml_completo = 0 OR substr(COALESCE(cnpj_destinatario, ''), 1, 8) = ? OR COALESCE(cnpj_destinatario, '') = '')")
        params.append(raiz)
    elif visao == "emitidas" and raiz:
        clausulas.append("substr(COALESCE(cnpj_emitente, ''), 1, 8) = ?")
        params.append(raiz)

    col_data = "substr(data_emissao, 1, 10)"
    if filtro.mes_ano and len(filtro.mes_ano.strip()) == 7:
        clausulas.append(f"substr({col_data}, 1, 7) = ?")
        params.append(filtro.mes_ano.strip())
    if filtro.data_inicio:
        clausulas.append(f"{col_data} >= ?")
        params.append(filtro.data_inicio.strip()[:10])
    if filtro.data_fim:
        clausulas.append(f"{col_data} <= ?")
        params.append(filtro.data_fim.strip()[:10])

    if filtro.busca and filtro.busca.strip():
        termo = filtro.busca.strip()
        termo_norm = normalizar_cnpj(termo)
        sub = [
            "UPPER(COALESCE(nome_emitente, '')) LIKE ?",
            "COALESCE(numero, '') LIKE ?",
            "COALESCE(chave_acesso, '') LIKE ?",
        ]
        params.extend([f"%{termo.upper()}%", f"%{termo}%", f"%{termo}%"])
        if termo_norm:
            sub.append("COALESCE(cnpj_emitente, '') LIKE ?")
            params.append(f"%{termo_norm}%")
        clausulas.append("(" + " OR ".join(sub) + ")")

    if filtro.valor_min is not None:
        clausulas.append("valor_total >= ?")
        params.append(float(filtro.valor_min))
    if filtro.valor_max is not None:
        clausulas.append("valor_total <= ?")
        params.append(float(filtro.valor_max))

    sit = (filtro.situacao or "").strip().upper()
    if sit == "COMPLETO":
        clausulas.append("tem_xml_completo = 1")
    elif sit == "RESUMO":
        clausulas.append("tem_xml_completo = 0")
    elif sit in ("AUTORIZADA", "CANCELADA", "DENEGADA"):
        clausulas.append("situacao = ?")
        params.append(sit)

    return " AND ".join(clausulas), params


def _formatar_linha_nfe(row) -> dict:
    item = dict(row)
    item["tem_xml_completo"] = bool(item.get("tem_xml_completo"))
    item["aguardando_xml"] = bool(item.get("aguardando_xml"))
    cnpj_e = item.get("cnpj_emitente") or ""
    item["cnpj_emitente_formatado"] = formatar_cnpj(cnpj_e) if len(cnpj_e) == 14 else cnpj_e
    return item


def consultar_nfe_notas(filtro: FiltroNFe, caminho_banco: Path | None = None) -> dict:
    col_ordem = COLUNAS_ORDEM_NFE.get(filtro.ordenar_por, "data_emissao")
    dir_ordem = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"
    pagina = max(1, int(filtro.pagina))
    por_pagina = max(1, min(200, int(filtro.por_pagina)))
    offset = (pagina - 1) * por_pagina

    with obter_conexao(caminho_banco) as conn:
        where_sql, params = _montar_where_nfe(conn, filtro)
        tot = conn.execute(
            f"""
            SELECT
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_total), 0) AS valor_total,
                COALESCE(SUM(valor_icms), 0) AS valor_icms,
                COALESCE(SUM(valor_ipi), 0) AS valor_ipi,
                COALESCE(SUM(valor_ibs), 0) AS valor_ibs,
                COALESCE(SUM(valor_cbs), 0) AS valor_cbs,
                SUM(CASE WHEN tem_xml_completo = 1 THEN 1 ELSE 0 END) AS qtd_completas,
                SUM(CASE WHEN tem_xml_completo = 0 THEN 1 ELSE 0 END) AS qtd_resumos
            FROM nfe_notas
            WHERE {where_sql}
            """,
            params,
        ).fetchone()

        rows = conn.execute(
            f"""
            SELECT
                id, ambiente, chave_acesso, numero, serie, data_emissao,
                cnpj_emitente, nome_emitente, uf_emitente,
                cnpj_destinatario, nome_destinatario, tp_nf,
                valor_total, valor_icms, valor_ipi, valor_ibs, valor_cbs,
                situacao, tem_xml_completo, status_manifestacao, aguardando_xml, protocolo
            FROM nfe_notas
            WHERE {where_sql}
            ORDER BY {col_ordem} {dir_ordem}, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, por_pagina, offset],
        ).fetchall()

    qtd = int(tot["quantidade"])
    total_paginas = max(1, (qtd + por_pagina - 1) // por_pagina)
    return {
        "itens": [_formatar_linha_nfe(r) for r in rows],
        "paginacao": {
            "pagina": pagina,
            "por_pagina": por_pagina,
            "total_registros": qtd,
            "total_paginas": total_paginas,
        },
        "totalizadores": {
            "quantidade": qtd,
            "valor_total": round(float(tot["valor_total"]), 2),
            "valor_icms": round(float(tot["valor_icms"]), 2),
            "valor_ipi": round(float(tot["valor_ipi"]), 2),
            "valor_ibs": round(float(tot["valor_ibs"]), 2),
            "valor_cbs": round(float(tot["valor_cbs"]), 2),
            "qtd_completas": int(tot["qtd_completas"] or 0),
            "qtd_resumos": int(tot["qtd_resumos"] or 0),
        },
    }


def listar_ids_nfe_filtrados(filtro: FiltroNFe, caminho_banco: Path | None = None) -> list[int]:
    col_ordem = COLUNAS_ORDEM_NFE.get(filtro.ordenar_por, "data_emissao")
    dir_ordem = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"
    with obter_conexao(caminho_banco) as conn:
        where_sql, params = _montar_where_nfe(conn, filtro)
        rows = conn.execute(
            f"SELECT id FROM nfe_notas WHERE {where_sql} ORDER BY {col_ordem} {dir_ordem}, id DESC",
            params,
        ).fetchall()
    return [int(r["id"]) for r in rows]


def obter_resumo_anual_nfe(
    *,
    ambiente: str,
    ano: int,
    visao: str = "recebidas",
    situacao: str | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    with obter_conexao(caminho_banco) as conn:
        filtro_base = FiltroNFe(ambiente=ambiente, visao=visao, situacao=situacao)
        where_base, params_base = _montar_where_nfe(conn, filtro_base)
        where_ano = f"{where_base} AND substr(data_emissao, 1, 4) = ?"
        params_ano = [*params_base, f"{int(ano):04d}"]

        rows_meses = conn.execute(
            f"""
            SELECT
                CAST(substr(data_emissao, 6, 2) AS INTEGER) AS mes,
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_total), 0) AS valor_total
            FROM nfe_notas
            WHERE {where_ano}
            GROUP BY mes
            """,
            params_ano,
        ).fetchall()

        rows_emit = conn.execute(
            f"""
            SELECT
                COALESCE(cnpj_emitente, '') AS cnpj,
                COALESCE(nome_emitente, 'Sem identificação') AS nome,
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_total), 0) AS valor_total
            FROM nfe_notas
            WHERE {where_ano}
            GROUP BY cnpj_emitente, nome_emitente
            ORDER BY valor_total DESC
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
                "valor_total": round(float(item["valor_total"]), 2) if item else 0.0,
            }
        )

    maiores = []
    for r in rows_emit:
        cnpj = str(r["cnpj"] or "")
        maiores.append(
            {
                "cnpj": cnpj,
                "cnpj_formatado": formatar_cnpj(cnpj) if len(cnpj) == 14 else cnpj,
                "nome": str(r["nome"] or "-"),
                "quantidade": int(r["quantidade"]),
                "valor_total": round(float(r["valor_total"]), 2),
            }
        )

    return {
        "ambiente": ambiente,
        "ano": int(ano),
        "meses": meses,
        "maiores_emitentes": maiores,
    }


def obter_nfe_detalhada(nota_id: int, caminho_banco: Path | None = None) -> dict | None:
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT
                n.*,
                dc.xml_original AS xml_completo,
                dr.xml_original AS xml_resumo
            FROM nfe_notas n
            LEFT JOIN documentos_dfe dc ON dc.id = n.completo_dfe_id
            LEFT JOIN documentos_dfe dr ON dr.id = n.resumo_dfe_id
            WHERE n.id = ?
            """,
            (int(nota_id),),
        ).fetchone()
        if not row:
            return None

        eventos = conn.execute(
            """
            SELECT id, tp_evento, sequencia, data_evento, descricao, justificativa, protocolo
            FROM nfe_eventos
            WHERE ambiente = ? AND chave_acesso = ?
            ORDER BY id ASC
            """,
            (row["ambiente"], row["chave_acesso"]),
        ).fetchall()

    nota = _formatar_linha_nfe(row)
    xml_completo = decifrar_xml(nota.pop("xml_completo", None) or "")
    xml_resumo = decifrar_xml(nota.pop("xml_resumo", None) or "")
    xml_principal = xml_completo or xml_resumo

    detalhes = None
    if xml_principal:
        try:
            detalhes = extrair_detalhes_completos_nfe(xml_principal)
        except ErroParserNFe:
            detalhes = None

    return {
        "nota": nota,
        "detalhes_xml": detalhes,
        "eventos": [dict(e) for e in eventos],
        "xml_original": xml_principal,
    }


def obter_contadores_nfe(ambiente: str, caminho_banco: Path | None = None) -> dict:
    with obter_conexao(caminho_banco) as conn:
        total_dfe = conn.execute(
            "SELECT COUNT(*) AS c FROM documentos_dfe WHERE tipo_servico = 'NFE' AND ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_notas = conn.execute(
            "SELECT COUNT(*) AS c FROM nfe_notas WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_completas = conn.execute(
            "SELECT COUNT(*) AS c FROM nfe_notas WHERE ambiente = ? AND tem_xml_completo = 1",
            (ambiente,),
        ).fetchone()["c"]
        total_eventos = conn.execute(
            "SELECT COUNT(*) AS c FROM nfe_eventos WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
    return {
        "total_dfe": int(total_dfe),
        "total_notas": int(total_notas),
        "total_completas": int(total_completas),
        "total_resumos": int(total_notas) - int(total_completas),
        "total_eventos": int(total_eventos),
    }


def limpar_nfe_ambiente(ambiente: str, caminho_banco: Path | None = None) -> dict:
    """Remove todas as NF-e, eventos NF-e e XMLs NF-e de um ambiente, sem alterar NFS-e nem travas NSU."""
    with obter_conexao(caminho_banco) as conn:
        cur_ev = conn.execute(
            "DELETE FROM nfe_eventos WHERE ambiente = ?",
            (ambiente,),
        )
        cur_notas = conn.execute(
            "DELETE FROM nfe_notas WHERE ambiente = ?",
            (ambiente,),
        )
        cur_dfe = conn.execute(
            "DELETE FROM documentos_dfe WHERE tipo_servico = 'NFE' AND ambiente = ?",
            (ambiente,),
        )
    return {
        "ambiente": ambiente,
        "notas_removidas": int(cur_notas.rowcount or 0),
        "eventos_removidos": int(cur_ev.rowcount or 0),
        "documentos_removidos": int(cur_dfe.rowcount or 0),
    }
