"""Repositório de sincronização, NSU, trava de consumo indevido e alerta de retenção para CT-e."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.seguranca.cofre_local import cifrar_xml, decifrar_xml
from telesys_nfse.cte.parser_cte import (
    EVENTOS_CANCELAMENTO_CTE,
    MAPA_MODAL_CTE,
    MAPA_TP_CTE,
    ErroParserCTe,
    detectar_tipo_xml_cte,
    extrair_detalhes_completos_cte,
    parsear_cte,
    parsear_evento_cte,
)

DIAS_ALERTA_RETENCAO_CTE = 60


@dataclass
class DocumentoCTePronto:
    """Documento docZip descompactado do CTeDistribuicaoDFe, pronto para gravação atômica."""

    nsu: int
    schema_xml: str
    conteudo_tipo: str  # CTE | EVENTO | OUTRO
    xml_original: str
    chave_acesso: str | None = None
    tipo_evento: str | None = None


def _hash_xml(xml_original: str) -> str:
    return hashlib.sha256(xml_original.encode("utf-8")).hexdigest()


def _enriquecer_cursor_cte(cursor: dict, agora_utc: datetime | None = None) -> dict:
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

    ult_sync_str = cursor.get("ultima_sincronizacao")
    dias_sem_sync: int | None = None
    alerta_60_dias = False
    if ult_sync_str:
        try:
            dt_ult = datetime.fromisoformat(str(ult_sync_str))
            if dt_ult.tzinfo is None:
                dt_ult = dt_ult.replace(tzinfo=timezone.utc)
            dias_sem_sync = max(0, int((agora - dt_ult).total_seconds() // 86400))
            alerta_60_dias = dias_sem_sync >= DIAS_ALERTA_RETENCAO_CTE
        except ValueError:
            pass

    cursor["bloqueado_consumo_indevido"] = bloqueado
    cursor["segundos_restantes"] = segundos_restantes
    cursor["dias_sem_sincronizar"] = dias_sem_sync
    cursor["alerta_retencao_60_dias"] = alerta_60_dias
    return cursor


def obter_cursor_cte(
    ambiente: str,
    cnpj_consulta: str,
    caminho_banco: Path | None = None,
    *,
    agora_utc: datetime | None = None,
) -> dict:
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                   ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            FROM controle_nsu
            WHERE tipo_servico = 'CTE' AND ambiente = ? AND cnpj_consulta = ?
            """,
            (ambiente, cnpj_consulta),
        ).fetchone()

    base = (
        dict(row)
        if row
        else {
            "ambiente": ambiente,
            "cnpj_consulta": cnpj_consulta,
            "ultimo_nsu": 0,
            "max_nsu": 0,
            "ultima_sincronizacao": None,
            "proxima_consulta_em": None,
            "ultimo_cstat": None,
        }
    )
    return _enriquecer_cursor_cte(base, agora_utc=agora_utc)


def listar_cursores_cte(
    ambiente: str | None = None,
    caminho_banco: Path | None = None,
    *,
    agora_utc: datetime | None = None,
) -> list[dict]:
    with obter_conexao(caminho_banco) as conn:
        if ambiente:
            rows = conn.execute(
                """
                SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                       ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
                FROM controle_nsu
                WHERE tipo_servico = 'CTE' AND ambiente = ?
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
                WHERE tipo_servico = 'CTE'
                ORDER BY ambiente ASC, cnpj_consulta ASC
                """
            ).fetchall()
    return [_enriquecer_cursor_cte(dict(r), agora_utc=agora_utc) for r in rows]


def registrar_bloqueio_consumo_cte(
    *,
    ambiente: str,
    cnpj_consulta: str,
    proxima_consulta_em: str,
    cstat: str,
    ult_nsu_alinhado: int | None = None,
    max_nsu: int | None = None,
    caminho_banco: Path | None = None,
) -> None:
    """Persiste horário de liberação após cStat=137, 656 ou ultNSU==maxNSU."""
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        atual = conn.execute(
            """
            SELECT ultimo_nsu, max_nsu FROM controle_nsu
            WHERE tipo_servico = 'CTE' AND ambiente = ? AND cnpj_consulta = ?
            """,
            (ambiente, cnpj_consulta),
        ).fetchone()
        ult_final = atual["ultimo_nsu"] if atual else 0
        if ult_nsu_alinhado is not None and ult_nsu_alinhado > ult_final:
            ult_final = ult_nsu_alinhado
        max_final = max(atual["max_nsu"] if atual else 0, max_nsu or 0, ult_final)

        conn.execute(
            """
            INSERT INTO controle_nsu (
                tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            )
            VALUES ('CTE', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tipo_servico, ambiente, cnpj_consulta) DO UPDATE SET
                ultimo_nsu = excluded.ultimo_nsu,
                max_nsu = excluded.max_nsu,
                ultima_sincronizacao = excluded.ultima_sincronizacao,
                proxima_consulta_em = excluded.proxima_consulta_em,
                ultimo_cstat = excluded.ultimo_cstat
            """,
            (ambiente, cnpj_consulta, ult_final, max_final, agora, proxima_consulta_em, cstat),
        )


def gravar_lote_cte_atomico(
    *,
    ambiente: str,
    cnpj_consulta: str,
    documentos: list[DocumentoCTePronto],
    novo_ult_nsu: int,
    novo_max_nsu: int,
    cstat: str,
    proxima_consulta_em: str | None = None,
    agora_iso: str | None = None,
    caminho_banco: Path | None = None,
) -> dict[str, int]:
    """Grava todos os docZips de CT-e e avança o cursor NSU na mesma transação atômica."""
    agora = agora_iso or datetime.now(timezone.utc).isoformat()
    docs_inseridos = 0
    notas_processadas = 0
    eventos_processados = 0

    with obter_conexao(caminho_banco) as conn:
        cnpjs_emp = _cnpjs_ativos_na_conexao(conn)
        for doc in documentos:
            h = _hash_xml(doc.xml_original)
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO documentos_dfe (
                    tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso,
                    tipo_documento, tipo_evento, schema_xml, conteudo_tipo,
                    xml_original, hash_xml, data_recebimento
                )
                VALUES ('CTE', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    h,
                    agora,
                ),
            )
            dfe_id: int | None = None
            if cur.rowcount and cur.rowcount > 0:
                docs_inseridos += 1
                dfe_id = int(cur.lastrowid)
            else:
                row_ex = conn.execute(
                    """
                    SELECT id FROM documentos_dfe
                    WHERE tipo_servico = 'CTE' AND ambiente = ? AND cnpj_consulta = ? AND nsu = ?
                    """,
                    (ambiente, cnpj_consulta, int(doc.nsu)),
                ).fetchone()
                if row_ex:
                    dfe_id = int(row_ex["id"])

            if dfe_id is not None:
                res_idx = indexar_xml_cte_na_conexao(
                    conn,
                    ambiente=ambiente,
                    documento_dfe_id=dfe_id,
                    xml_original=doc.xml_original,
                    cnpjs_empresa=cnpjs_emp,
                )
                if res_idx["tipo"] == "CTE":
                    notas_processadas += 1
                elif res_idx["tipo"] == "EVENTO":
                    eventos_processados += 1

        conn.execute(
            """
            INSERT INTO controle_nsu (
                tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu,
                ultima_sincronizacao, proxima_consulta_em, ultimo_cstat
            )
            VALUES ('CTE', ?, ?, ?, ?, ?, ?, ?)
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
                int(max(novo_max_nsu, novo_ult_nsu)),
                agora,
                proxima_consulta_em,
                cstat,
            ),
        )

    return {
        "documentos_inseridos": docs_inseridos,
        "notas_processadas": notas_processadas,
        "eventos_processados": eventos_processados,
    }


def iniciar_log_sync_cte(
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
                tipo_servico, ambiente, cnpj_consulta, inicio_em,
                nsu_inicial, nsu_final, status, mensagem
            )
            VALUES ('CTE', ?, ?, ?, ?, ?, 'EM_ANDAMENTO', 'Iniciando sincronização CT-e...')
            """,
            (ambiente, cnpj_consulta, agora, int(nsu_inicial), int(nsu_inicial)),
        )
        return int(cur.lastrowid)


def finalizar_log_sync_cte(
    *,
    log_id: int,
    nsu_final: int,
    documentos_baixados: int,
    notas_inseridas: int,
    eventos_processados: int,
    status: str,
    ultimo_cstat: str | None = None,
    proxima_consulta_em: str | None = None,
    mensagem: str = "",
    caminho_banco: Path | None = None,
) -> None:
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        conn.execute(
            """
            UPDATE log_sincronizacao
            SET fim_em = ?, nsu_final = ?, documentos_baixados = ?,
                notas_inseridas = ?, eventos_processados = ?, status = ?,
                ultimo_cstat = ?, proxima_consulta_em = ?, mensagem = ?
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


def listar_historico_sync_cte(limite: int = 30, caminho_banco: Path | None = None) -> list[dict]:
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, ambiente, cnpj_consulta, inicio_em, fim_em,
                   nsu_inicial, nsu_final, documentos_baixados,
                   notas_inseridas, eventos_processados, status,
                   ultimo_cstat, proxima_consulta_em, mensagem
            FROM log_sincronizacao
            WHERE tipo_servico = 'CTE'
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(limite),),
        ).fetchall()
    return [dict(r) for r in rows]


def obter_contadores_cte(ambiente: str, caminho_banco: Path | None = None) -> dict[str, int]:
    with obter_conexao(caminho_banco) as conn:
        total_dfe = conn.execute(
            "SELECT COUNT(*) AS c FROM documentos_dfe WHERE tipo_servico = 'CTE' AND ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_notas = conn.execute(
            "SELECT COUNT(*) AS c FROM cte_notas WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_outros_modelos = conn.execute(
            "SELECT COUNT(*) AS c FROM cte_notas WHERE ambiente = ? AND modelo != '57'",
            (ambiente,),
        ).fetchone()["c"]
        total_eventos = conn.execute(
            "SELECT COUNT(*) AS c FROM cte_eventos WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
    return {
        "total_dfe": int(total_dfe),
        "total_notas": int(total_notas),
        "total_outros_modelos": int(total_outros_modelos),
        "total_eventos": int(total_eventos),
    }


def limpar_cte_ambiente(ambiente: str, caminho_banco: Path | None = None) -> dict:
    """Remove todos os CT-e, eventos CT-e e XMLs CT-e de um ambiente, sem alterar NFS-e nem NF-e."""
    with obter_conexao(caminho_banco) as conn:
        cur_ev = conn.execute("DELETE FROM cte_eventos WHERE ambiente = ?", (ambiente,))
        cur_notas = conn.execute("DELETE FROM cte_notas WHERE ambiente = ?", (ambiente,))
        cur_dfe = conn.execute(
            "DELETE FROM documentos_dfe WHERE tipo_servico = 'CTE' AND ambiente = ?",
            (ambiente,),
        )
    return {
        "ambiente": ambiente,
        "notas_removidas": int(cur_notas.rowcount or 0),
        "eventos_removidos": int(cur_ev.rowcount or 0),
        "documentos_removidos": int(cur_dfe.rowcount or 0),
    }


# ── Indexação, Reconciliação de Eventos e Consultas (Fase 3) ─────────────────


def _cnpjs_ativos_na_conexao(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT cnpj FROM empresas WHERE ativo = 1").fetchall()
    cnpjs = {normalizar_cnpj(r["cnpj"]) for r in rows if r["cnpj"]}
    cfg = conn.execute("SELECT valor FROM configuracoes WHERE chave = 'cert_cnpj'").fetchone()
    if cfg and cfg["valor"]:
        cnpjs.add(normalizar_cnpj(cfg["valor"]))
    return {c for c in cnpjs if c}


def obter_cnpjs_empresa_ativos(caminho_banco: Path | None = None) -> set[str]:
    with obter_conexao(caminho_banco) as conn:
        return _cnpjs_ativos_na_conexao(conn)


def indexar_xml_cte_na_conexao(
    conn: sqlite3.Connection,
    *,
    ambiente: str,
    documento_dfe_id: int,
    xml_original: str,
    cnpjs_empresa: set[str] | None = None,
) -> dict[str, Any]:
    """Indexa um XML de CT-e ou evento de CT-e dentro de uma transação aberta."""
    agora = datetime.now(timezone.utc).isoformat()
    tipo = detectar_tipo_xml_cte(xml_original)

    if tipo == "CTE":
        try:
            d = parsear_cte(xml_original, cnpjs_empresa=cnpjs_empresa)
        except ErroParserCTe:
            return {"tipo": "OUTRO", "chave": ""}

        # Verifica se já existe evento de cancelamento pendente (chegou antes do CT-e)
        evs_pend = conn.execute(
            """
            SELECT id, tp_evento FROM cte_eventos
            WHERE ambiente = ? AND chave_acesso = ? AND aplicado = 0
            """,
            (ambiente, d.chave_acesso),
        ).fetchall()
        situacao_final = d.situacao
        ids_aplicar: list[int] = []
        for ev in evs_pend:
            if ev["tp_evento"] in EVENTOS_CANCELAMENTO_CTE:
                situacao_final = "CANCELADA"
            ids_aplicar.append(int(ev["id"]))

        conn.execute(
            """
            INSERT INTO cte_notas (
                ambiente, chave_acesso, modelo, numero, serie, tp_cte, modal, data_emissao,
                cnpj_emitente, nome_emitente, uf_emitente,
                cnpj_remetente, nome_remetente, cnpj_destinatario, nome_destinatario,
                cnpj_tomador, nome_tomador, papel_empresa,
                uf_inicio, mun_inicio, uf_fim, mun_fim,
                valor_prestacao, valor_receber, valor_icms, valor_ibs, valor_cbs,
                situacao, chaves_nfe_json, chaves_nfe_ocultas, protocolo,
                documento_dfe_id, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ambiente, chave_acesso) DO UPDATE SET
                modelo = excluded.modelo,
                numero = excluded.numero,
                serie = excluded.serie,
                tp_cte = excluded.tp_cte,
                modal = excluded.modal,
                data_emissao = excluded.data_emissao,
                cnpj_emitente = excluded.cnpj_emitente,
                nome_emitente = excluded.nome_emitente,
                uf_emitente = excluded.uf_emitente,
                cnpj_remetente = excluded.cnpj_remetente,
                nome_remetente = excluded.nome_remetente,
                cnpj_destinatario = excluded.cnpj_destinatario,
                nome_destinatario = excluded.nome_destinatario,
                cnpj_tomador = excluded.cnpj_tomador,
                nome_tomador = excluded.nome_tomador,
                papel_empresa = excluded.papel_empresa,
                uf_inicio = excluded.uf_inicio,
                mun_inicio = excluded.mun_inicio,
                uf_fim = excluded.uf_fim,
                mun_fim = excluded.mun_fim,
                valor_prestacao = excluded.valor_prestacao,
                valor_receber = excluded.valor_receber,
                valor_icms = excluded.valor_icms,
                valor_ibs = excluded.valor_ibs,
                valor_cbs = excluded.valor_cbs,
                situacao = CASE
                    WHEN cte_notas.situacao = 'CANCELADA' THEN 'CANCELADA'
                    ELSE excluded.situacao
                END,
                chaves_nfe_json = excluded.chaves_nfe_json,
                chaves_nfe_ocultas = excluded.chaves_nfe_ocultas,
                protocolo = COALESCE(NULLIF(excluded.protocolo, ''), cte_notas.protocolo),
                documento_dfe_id = excluded.documento_dfe_id,
                atualizado_em = excluded.atualizado_em
            """,
            (
                ambiente,
                d.chave_acesso,
                d.modelo,
                d.numero,
                d.serie,
                d.tp_cte,
                d.modal,
                d.data_emissao,
                d.cnpj_emitente,
                d.nome_emitente,
                d.uf_emitente,
                d.cnpj_remetente,
                d.nome_remetente,
                d.cnpj_destinatario,
                d.nome_destinatario,
                d.cnpj_tomador,
                d.nome_tomador,
                d.papel_empresa,
                d.uf_inicio,
                d.mun_inicio,
                d.uf_fim,
                d.mun_fim,
                d.valor_prestacao,
                d.valor_receber,
                d.valor_icms,
                d.valor_ibs,
                d.valor_cbs,
                situacao_final,
                json.dumps(d.chaves_nfe),
                1 if d.chaves_nfe_ocultas else 0,
                d.protocolo,
                documento_dfe_id,
                agora,
            ),
        )
        conn.execute(
            "UPDATE documentos_dfe SET chave_acesso = ? WHERE id = ?",
            (d.chave_acesso, documento_dfe_id),
        )
        if ids_aplicar:
            conn.executemany("UPDATE cte_eventos SET aplicado = 1 WHERE id = ?", [(i,) for i in ids_aplicar])
        return {"tipo": "CTE", "chave": d.chave_acesso, "modelo": d.modelo}

    if tipo == "EVENTO":
        try:
            ev = parsear_evento_cte(xml_original)
        except ErroParserCTe:
            return {"tipo": "OUTRO", "chave": ""}

        nota_ex = conn.execute(
            "SELECT id FROM cte_notas WHERE ambiente = ? AND chave_acesso = ?",
            (ambiente, ev.chave_acesso),
        ).fetchone()
        aplicado = 0
        if nota_ex:
            if ev.tp_evento in EVENTOS_CANCELAMENTO_CTE:
                conn.execute(
                    "UPDATE cte_notas SET situacao = 'CANCELADA', atualizado_em = ? WHERE id = ?",
                    (agora, nota_ex["id"]),
                )
            aplicado = 1

        conn.execute(
            """
            INSERT INTO cte_eventos (
                ambiente, chave_acesso, tp_evento, sequencia, data_evento,
                descricao, justificativa, protocolo, aplicado, documento_dfe_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ambiente,
                ev.chave_acesso,
                ev.tp_evento,
                ev.sequencia,
                ev.data_evento,
                ev.descricao,
                ev.justificativa,
                ev.protocolo,
                aplicado,
                documento_dfe_id,
            ),
        )
        conn.execute(
            "UPDATE documentos_dfe SET chave_acesso = ?, tipo_evento = ? WHERE id = ?",
            (ev.chave_acesso, ev.tp_evento, documento_dfe_id),
        )
        return {"tipo": "EVENTO", "chave": ev.chave_acesso}

    return {"tipo": "OUTRO", "chave": ""}


@dataclass
class FiltroCTe:
    ambiente: str = "homologacao"
    mes_ano: str | None = None
    data_inicio: str | None = None
    data_fim: str | None = None
    busca: str | None = None
    papel_empresa: str | None = None
    tp_cte: str | None = None
    modal: str | None = None
    uf_inicio: str | None = None
    uf_fim: str | None = None
    situacao: str | None = None
    ordenar_por: str = "data_emissao"
    direcao: str = "desc"
    pagina: int = 1
    por_pagina: int = 25


ORDENACOES_CTE_VALIDAS: dict[str, str] = {
    "data_emissao": "substr(COALESCE(data_emissao, ''), 1, 10)",
    "competencia": "substr(COALESCE(data_emissao, ''), 1, 10)",
    "numero": "CAST(COALESCE(numero, '0') AS INTEGER)",
    "emitente": "UPPER(COALESCE(nome_emitente, ''))",
    "prestador": "UPPER(COALESCE(nome_emitente, ''))",
    "valor_prestacao": "COALESCE(valor_prestacao, 0)",
    "valor_liquido": "COALESCE(valor_receber, 0)",
    "valor_icms": "COALESCE(valor_icms, 0)",
}


def _montar_where_cte(filtro: FiltroCTe) -> tuple[str, list[Any]]:
    clausulas = ["ambiente = ?"]
    params: list[Any] = [filtro.ambiente]

    if filtro.mes_ano and len(filtro.mes_ano.strip()) == 7:
        clausulas.append("substr(COALESCE(data_emissao, ''), 1, 7) = ?")
        params.append(filtro.mes_ano.strip())
    else:
        if filtro.data_inicio:
            clausulas.append("substr(COALESCE(data_emissao, ''), 1, 10) >= ?")
            params.append(filtro.data_inicio.strip()[:10])
        if filtro.data_fim:
            clausulas.append("substr(COALESCE(data_emissao, ''), 1, 10) <= ?")
            params.append(filtro.data_fim.strip()[:10])

    if filtro.situacao:
        clausulas.append("situacao = ?")
        params.append(filtro.situacao.strip().upper())

    if filtro.papel_empresa:
        clausulas.append("papel_empresa = ?")
        params.append(filtro.papel_empresa.strip().upper())

    if filtro.tp_cte is not None and str(filtro.tp_cte).strip() != "":
        clausulas.append("tp_cte = ?")
        params.append(str(filtro.tp_cte).strip())

    if filtro.modal:
        clausulas.append("modal = ?")
        params.append(filtro.modal.strip())

    if filtro.uf_inicio:
        clausulas.append("UPPER(uf_inicio) = ?")
        params.append(filtro.uf_inicio.strip().upper())

    if filtro.uf_fim:
        clausulas.append("UPPER(uf_fim) = ?")
        params.append(filtro.uf_fim.strip().upper())

    if filtro.busca and filtro.busca.strip():
        termo = f"%{filtro.busca.strip().upper()}%"
        limpo = f"%{normalizar_cnpj(filtro.busca.strip())}%"
        clausulas.append(
            "("
            "UPPER(COALESCE(nome_emitente, '')) LIKE ? OR "
            "UPPER(COALESCE(nome_remetente, '')) LIKE ? OR "
            "UPPER(COALESCE(nome_destinatario, '')) LIKE ? OR "
            "UPPER(COALESCE(cnpj_emitente, '')) LIKE ? OR "
            "COALESCE(numero, '') LIKE ? OR "
            "UPPER(COALESCE(chave_acesso, '')) LIKE ?"
            ")"
        )
        params.extend([termo, termo, termo, limpo, termo, limpo])

    return " AND ".join(clausulas), params


def _formatar_linha_cte(row: sqlite3.Row) -> dict:
    d = dict(row)
    c_em = d.get("cnpj_emitente") or ""
    d["cnpj_emitente_formatado"] = formatar_cnpj(c_em) if len(c_em) == 14 else c_em
    d["tp_cte_nome"] = MAPA_TP_CTE.get(str(d.get("tp_cte") or "0"), str(d.get("tp_cte") or "0"))
    d["modal_nome"] = MAPA_MODAL_CTE.get(str(d.get("modal") or "01"), str(d.get("modal") or "01"))
    d["chaves_nfe_ocultas"] = bool(d.get("chaves_nfe_ocultas"))
    try:
        d["chaves_nfe"] = json.loads(d.get("chaves_nfe_json") or "[]")
    except Exception:
        d["chaves_nfe"] = []
    return d


def consultar_cte_notas(filtro: FiltroCTe, caminho_banco: Path | None = None) -> dict:
    where_sql, params = _montar_where_cte(filtro)
    col_ordem = ORDENACOES_CTE_VALIDAS.get(filtro.ordenar_por, ORDENACOES_CTE_VALIDAS["data_emissao"])
    dir_sql = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"
    offset = (max(1, filtro.pagina) - 1) * max(1, filtro.por_pagina)

    with obter_conexao(caminho_banco) as conn:
        tot = conn.execute(
            f"""
            SELECT
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_prestacao), 0) AS valor_prestacao,
                COALESCE(SUM(valor_receber), 0) AS valor_receber,
                COALESCE(SUM(valor_icms), 0) AS valor_icms,
                COALESCE(SUM(valor_ibs), 0) AS valor_ibs,
                COALESCE(SUM(valor_cbs), 0) AS valor_cbs
            FROM cte_notas
            WHERE {where_sql}
            """,
            params,
        ).fetchone()

        rows = conn.execute(
            f"""
            SELECT * FROM cte_notas
            WHERE {where_sql}
            ORDER BY {col_ordem} {dir_sql}, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, int(filtro.por_pagina), int(offset)],
        ).fetchall()

    total_reg = int(tot["quantidade"])
    total_pags = max(1, (total_reg + filtro.por_pagina - 1) // filtro.por_pagina)
    return {
        "itens": [_formatar_linha_cte(r) for r in rows],
        "paginacao": {
            "pagina": filtro.pagina,
            "por_pagina": filtro.por_pagina,
            "total_registros": total_reg,
            "total_paginas": total_pags,
        },
        "totalizadores": {
            "quantidade": total_reg,
            "valor_prestacao": float(tot["valor_prestacao"]),
            "valor_receber": float(tot["valor_receber"]),
            "valor_icms": float(tot["valor_icms"]),
            "valor_ibs": float(tot["valor_ibs"]),
            "valor_cbs": float(tot["valor_cbs"]),
        },
    }


def listar_ids_cte_filtrados(filtro: FiltroCTe, caminho_banco: Path | None = None) -> list[int]:
    where_sql, params = _montar_where_cte(filtro)
    col_ordem = ORDENACOES_CTE_VALIDAS.get(filtro.ordenar_por, ORDENACOES_CTE_VALIDAS["data_emissao"])
    dir_sql = "ASC" if (filtro.direcao or "").lower() == "asc" else "DESC"
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"SELECT id FROM cte_notas WHERE {where_sql} ORDER BY {col_ordem} {dir_sql}, id DESC",
            params,
        ).fetchall()
    return [int(r["id"]) for r in rows]


def obter_resumo_anual_cte(
    *,
    ambiente: str,
    ano: int,
    situacao: str | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    clausulas = ["ambiente = ?", "substr(COALESCE(data_emissao, ''), 1, 4) = ?"]
    params: list[Any] = [ambiente, str(ano)]
    if situacao:
        clausulas.append("situacao = ?")
        params.append(situacao.strip().upper())

    where_sql = " AND ".join(clausulas)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                CAST(substr(data_emissao, 6, 2) AS INTEGER) AS mes,
                COUNT(*) AS quantidade,
                COALESCE(SUM(valor_prestacao), 0) AS valor_prestacao,
                COALESCE(SUM(valor_receber), 0) AS valor_receber,
                COALESCE(SUM(valor_icms), 0) AS valor_icms
            FROM cte_notas
            WHERE {where_sql}
            GROUP BY mes
            """,
            params,
        ).fetchall()

    por_mes = {int(r["mes"]): dict(r) for r in rows if r["mes"] is not None}
    meses = []
    tot_qtd = 0
    tot_prest = 0.0
    tot_rec = 0.0
    for m in range(1, 13):
        info = por_mes.get(m, {})
        qtd = int(info.get("quantidade", 0))
        vp = float(info.get("valor_prestacao", 0.0))
        vr = float(info.get("valor_receber", 0.0))
        tot_qtd += qtd
        tot_prest += vp
        tot_rec += vr
        meses.append(
            {
                "mes": m,
                "quantidade": qtd,
                "valor_servicos": vp,  # compatibilidade com régua visual
                "valor_liquido": vr,
                "valor_prestacao": vp,
                "valor_receber": vr,
            }
        )

    return {
        "ano": int(ano),
        "ambiente": ambiente,
        "meses": meses,
        "total_anual": {
            "quantidade": tot_qtd,
            "valor_prestacao": tot_prest,
            "valor_receber": tot_rec,
        },
    }


def obter_cte_detalhada(nota_id: int, caminho_banco: Path | None = None) -> dict | None:
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT c.*, d.xml_original
            FROM cte_notas c
            LEFT JOIN documentos_dfe d ON d.id = c.documento_dfe_id
            WHERE c.id = ?
            """,
            (int(nota_id),),
        ).fetchone()
        if not row:
            return None

        cnpjs_emp = _cnpjs_ativos_na_conexao(conn)
        eventos = conn.execute(
            """
            SELECT id, tp_evento, sequencia, data_evento, descricao, justificativa, protocolo
            FROM cte_eventos
            WHERE ambiente = ? AND chave_acesso = ?
            ORDER BY id ASC
            """,
            (row["ambiente"], row["chave_acesso"]),
        ).fetchall()

        nota = _formatar_linha_cte(row)
        xml_original = decifrar_xml(nota.pop("xml_original", None) or "")

        # Vínculo com NF-e já existentes no sistema
        nfes_vinculadas: list[dict] = []
        chaves_nfe = nota.get("chaves_nfe") or []
        if chaves_nfe:
            ph = ",".join("?" for _ in chaves_nfe)
            nfe_rows = conn.execute(
                f"""
                SELECT id, chave_acesso, numero, serie, nome_emitente, valor_total, situacao
                FROM nfe_notas
                WHERE chave_acesso IN ({ph})
                """,
                chaves_nfe,
            ).fetchall()
            mapa_nfe = {r["chave_acesso"]: dict(r) for r in nfe_rows}
            for ch in chaves_nfe:
                encontrada = mapa_nfe.get(ch)
                nfes_vinculadas.append(
                    {
                        "chave_acesso": ch,
                        "encontrada": encontrada is not None,
                        "nfe_id": encontrada["id"] if encontrada else None,
                        "numero": encontrada["numero"] if encontrada else None,
                        "emitente": encontrada["nome_emitente"] if encontrada else None,
                        "valor_total": encontrada["valor_total"] if encontrada else None,
                        "situacao": encontrada["situacao"] if encontrada else None,
                    }
                )

    detalhes = None
    if xml_original:
        try:
            detalhes = extrair_detalhes_completos_cte(xml_original, cnpjs_empresa=cnpjs_emp)
        except ErroParserCTe:
            detalhes = None

    return {
        "nota": nota,
        "detalhes_xml": detalhes,
        "eventos": [dict(e) for e in eventos],
        "nfes_vinculadas": nfes_vinculadas,
        "xml_original": xml_original,
    }
