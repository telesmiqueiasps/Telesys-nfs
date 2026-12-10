"""Repositório de sincronização ADN: controle de NSU, documentos DF-e, eventos e histórico."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.seguranca.cofre_local import cifrar_xml, decifrar_xml
from telesys_nfse.xml.parser_eventos import parsear_evento_xml
from telesys_nfse.xml.parser_nfse import ErroParserXML, parsear_nfse_xml

# Mapeamento oficial baseado no enum TipoEvento de adn-contribuinte.openapi.json
MAPA_SITUACAO_EVENTO: dict[str, str] = {
    "CANCELAMENTO": "CANCELADA",
    "CANCELAMENTO_DEFERIDO_ANALISE_FISCAL": "CANCELADA",
    "CANCELAMENTO_POR_OFICIO": "CANCELADA",
    "CANCELAMENTO_POR_SUBSTITUICAO": "SUBSTITUIDA",
    "BLOQUEIO_POR_OFICIO": "BLOQUEADA",
    "DESBLOQUEIO_POR_OFICIO": "ATIVA",
}


@dataclass
class DocumentoPronto:
    """Documento DF-e já descompactado, pronto para persistência atômica."""

    nsu: int
    chave_acesso: str | None
    tipo_documento: str
    tipo_evento: str | None
    xml_original: str
    data_hora_geracao: str | None


def _hash_xml(xml_original: str) -> str:
    return hashlib.sha256(xml_original.encode("utf-8")).hexdigest()


def obter_cursor_nsu(
    ambiente: str,
    cnpj_consulta: str,
    caminho_banco: Path | None = None,
) -> dict:
    """Retorna o estado atual do cursor de NSU para o par (ambiente, cnpj_consulta)."""
    with obter_conexao(caminho_banco) as conn:
        row = conn.execute(
            """
            SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao
            FROM controle_nsu
            WHERE tipo_servico = 'NFSE' AND ambiente = ? AND cnpj_consulta = ?
            """,
            (ambiente, cnpj_consulta),
        ).fetchone()

    if not row:
        return {
            "ambiente": ambiente,
            "cnpj_consulta": cnpj_consulta,
            "ultimo_nsu": 0,
            "max_nsu": 0,
            "ultima_sincronizacao": None,
        }
    return dict(row)


def listar_cursores_nsu(
    ambiente: str | None = None,
    caminho_banco: Path | None = None,
) -> list[dict]:
    """Lista todos os cursores de NSU salvos (opcionalmente filtrados por ambiente)."""
    with obter_conexao(caminho_banco) as conn:
        if ambiente:
            rows = conn.execute(
                """
                SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao
                FROM controle_nsu
                WHERE tipo_servico = 'NFSE' AND ambiente = ?
                ORDER BY cnpj_consulta ASC
                """,
                (ambiente,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao
                FROM controle_nsu
                WHERE tipo_servico = 'NFSE'
                ORDER BY ambiente ASC, cnpj_consulta ASC
                """
            ).fetchall()
    return [dict(r) for r in rows]


def _aplicar_eventos_pendentes_na_nota(
    conn: sqlite3.Connection,
    ambiente: str,
    chave_acesso: str,
    agora: str,
) -> int:
    """Aplica à nota todos os eventos pendentes que chegaram antes dela."""
    eventos = conn.execute(
        """
        SELECT id, tipo_evento, protocolo, descricao, documento_dfe_id
        FROM eventos_nota
        WHERE ambiente = ? AND chave_acesso = ? AND aplicado = 0
        ORDER BY id ASC
        """,
        (ambiente, chave_acesso),
    ).fetchall()

    aplicados = 0
    for ev in eventos:
        nova_situacao = MAPA_SITUACAO_EVENTO.get(str(ev["tipo_evento"]))
        chave_substituta = None
        if str(ev["tipo_evento"]) == "CANCELAMENTO_POR_SUBSTITUICAO" and ev["documento_dfe_id"]:
            row_xml = conn.execute(
                "SELECT xml_original FROM documentos_dfe WHERE id = ?",
                (ev["documento_dfe_id"],),
            ).fetchone()
            if row_xml:
                try:
                    dados_ev = parsear_evento_xml(decifrar_xml(str(row_xml["xml_original"])))
                    chave_substituta = dados_ev.chave_substituta
                except ErroParserXML:
                    pass

        if nova_situacao:
            if chave_substituta:
                conn.execute(
                    """
                    UPDATE notas_fiscais
                    SET situacao = ?, chave_substituta = ?, atualizado_em = ?
                    WHERE ambiente = ? AND chave_acesso = ?
                    """,
                    (nova_situacao, chave_substituta, agora, ambiente, chave_acesso),
                )
            else:
                conn.execute(
                    """
                    UPDATE notas_fiscais
                    SET situacao = ?, atualizado_em = ?
                    WHERE ambiente = ? AND chave_acesso = ?
                    """,
                    (nova_situacao, agora, ambiente, chave_acesso),
                )
        conn.execute("UPDATE eventos_nota SET aplicado = 1 WHERE id = ?", (ev["id"],))
        aplicados += 1
    return aplicados


def _obter_contexto_empresas(conn: sqlite3.Connection, cnpj_consulta: str) -> tuple[set[str], str | None]:
    cnpjs = {cnpj_consulta} if cnpj_consulta else set()
    for row in conn.execute("SELECT cnpj FROM empresas").fetchall():
        cnpjs.add(str(row["cnpj"]))
    row_raiz = conn.execute(
        "SELECT valor FROM configuracoes WHERE chave = 'cert_raiz_cnpj'"
    ).fetchone()
    raiz = str(row_raiz["valor"]) if row_raiz and row_raiz["valor"] else None
    if not raiz and cnpj_consulta and len(cnpj_consulta) >= 8:
        raiz = cnpj_consulta[:8]
    return cnpjs, raiz


def _upsert_nota_from_xml(
    conn: sqlite3.Connection,
    *,
    ambiente: str,
    chave_fallback: str,
    xml_original: str,
    doc_dfe_id: int | None,
    cnpjs_empresa: set[str],
    raiz_empresa: str | None,
    agora: str,
) -> tuple[bool, str]:
    """Extrai campos do XML e insere/atualiza o registro em notas_fiscais."""
    try:
        dados = parsear_nfse_xml(
            xml_original,
            chave_acesso_fallback=chave_fallback,
            cnpjs_empresa=cnpjs_empresa,
            raiz_empresa=raiz_empresa,
        )
    except ErroParserXML:
        chave = chave_fallback.strip()
        if not chave:
            return False, ""
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO notas_fiscais (
                ambiente, chave_acesso, situacao, documento_dfe_id, atualizado_em
            )
            VALUES (?, ?, 'ATIVA', ?, ?)
            """,
            (ambiente, chave, doc_dfe_id, agora),
        )
        return cur.rowcount > 0, chave

    chave = dados.chave_acesso or chave_fallback.strip()
    if not chave:
        return False, ""

    existente = conn.execute(
        "SELECT id FROM notas_fiscais WHERE ambiente = ? AND chave_acesso = ?",
        (ambiente, chave),
    ).fetchone()

    conn.execute(
        """
        INSERT INTO notas_fiscais (
            ambiente, chave_acesso, numero, serie, data_emissao, competencia,
            cnpj_prestador, nome_prestador, cnpj_tomador, nome_tomador,
            cnpj_intermediario, nome_intermediario, papel_empresa,
            codigo_municipio, municipio, uf,
            valor_servicos, valor_iss, iss_retido, valor_retencoes,
            valor_liquido, valor_ibs, valor_cbs, situacao,
            chave_substituida, documento_dfe_id, atualizado_em
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ATIVA', ?, ?, ?)
        ON CONFLICT(ambiente, chave_acesso) DO UPDATE SET
            numero = excluded.numero,
            serie = excluded.serie,
            data_emissao = excluded.data_emissao,
            competencia = excluded.competencia,
            cnpj_prestador = excluded.cnpj_prestador,
            nome_prestador = excluded.nome_prestador,
            cnpj_tomador = excluded.cnpj_tomador,
            nome_tomador = excluded.nome_tomador,
            cnpj_intermediario = excluded.cnpj_intermediario,
            nome_intermediario = excluded.nome_intermediario,
            papel_empresa = excluded.papel_empresa,
            codigo_municipio = excluded.codigo_municipio,
            municipio = excluded.municipio,
            uf = excluded.uf,
            valor_servicos = excluded.valor_servicos,
            valor_iss = excluded.valor_iss,
            iss_retido = excluded.iss_retido,
            valor_retencoes = excluded.valor_retencoes,
            valor_liquido = excluded.valor_liquido,
            valor_ibs = excluded.valor_ibs,
            valor_cbs = excluded.valor_cbs,
            chave_substituida = COALESCE(excluded.chave_substituida, notas_fiscais.chave_substituida),
            documento_dfe_id = COALESCE(excluded.documento_dfe_id, notas_fiscais.documento_dfe_id),
            atualizado_em = excluded.atualizado_em
        """,
        (
            ambiente,
            chave,
            dados.numero,
            dados.serie,
            dados.data_emissao,
            dados.competencia,
            dados.cnpj_prestador,
            dados.nome_prestador,
            dados.cnpj_tomador,
            dados.nome_tomador,
            dados.cnpj_intermediario,
            dados.nome_intermediario,
            dados.papel_empresa,
            dados.codigo_municipio,
            dados.municipio,
            dados.uf,
            dados.valor_servicos,
            dados.valor_iss,
            1 if dados.iss_retido else 0,
            dados.valor_retencoes,
            dados.valor_liquido,
            dados.valor_ibs,
            dados.valor_cbs,
            dados.chave_substituida,
            doc_dfe_id,
            agora,
        ),
    )
    return existente is None, chave


def gravar_lote_atomico(
    *,
    ambiente: str,
    cnpj_consulta: str,
    documentos: list[DocumentoPronto],
    novo_ultimo_nsu: int,
    caminho_banco: Path | None = None,
) -> dict:
    """Grava todos os documentos do lote, eventos e o novo último NSU na MESMA transação.

    Se qualquer falha ocorrer durante a gravação do lote, toda a transação sofre rollback
    e o cursor de NSU não avança, garantindo que nenhuma nota seja pulada.
    """
    agora = datetime.now(timezone.utc).isoformat()
    docs_inseridos = 0
    notas_inseridas = 0
    eventos_processados = 0

    with obter_conexao(caminho_banco) as conn:
        cnpjs_empresa, raiz_empresa = _obter_contexto_empresas(conn, cnpj_consulta)

        for doc in documentos:
            xml_hash = _hash_xml(doc.xml_original)
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO documentos_dfe (
                    tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso, tipo_documento,
                    tipo_evento, xml_original, hash_xml, data_recebimento
                )
                VALUES ('NFSE', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ambiente,
                    cnpj_consulta,
                    int(doc.nsu),
                    doc.chave_acesso,
                    doc.tipo_documento,
                    doc.tipo_evento,
                    cifrar_xml(doc.xml_original),
                    xml_hash,
                    doc.data_hora_geracao or agora,
                ),
            )
            if cur.rowcount > 0:
                docs_inseridos += 1
                doc_dfe_id = int(cur.lastrowid)
            else:
                row_existente = conn.execute(
                    """
                    SELECT id FROM documentos_dfe
                    WHERE tipo_servico = 'NFSE' AND ambiente = ? AND cnpj_consulta = ? AND nsu = ?
                    """,
                    (ambiente, cnpj_consulta, int(doc.nsu)),
                ).fetchone()
                doc_dfe_id = int(row_existente["id"]) if row_existente else None

            tipo_doc = (doc.tipo_documento or "").upper()
            chave = (doc.chave_acesso or "").strip()

            if tipo_doc == "NFSE":
                inserida, chave_final = _upsert_nota_from_xml(
                    conn,
                    ambiente=ambiente,
                    chave_fallback=chave,
                    xml_original=doc.xml_original,
                    doc_dfe_id=doc_dfe_id,
                    cnpjs_empresa=cnpjs_empresa,
                    raiz_empresa=raiz_empresa,
                    agora=agora,
                )
                if inserida:
                    notas_inseridas += 1
                if chave_final:
                    _aplicar_eventos_pendentes_na_nota(conn, ambiente, chave_final, agora)

            elif tipo_doc == "EVENTO" or doc.tipo_evento:
                tipo_ev = (doc.tipo_evento or "EVENTO").upper()
                seq_ev = int(doc.nsu)
                data_ev = doc.data_hora_geracao or agora
                desc_ev = ""
                prot_ev = ""
                try:
                    dados_ev = parsear_evento_xml(
                        doc.xml_original,
                        chave_acesso_fallback=chave,
                        tipo_evento_fallback=tipo_ev,
                        sequencia_fallback=seq_ev,
                    )
                    chave = dados_ev.chave_acesso or chave
                    tipo_ev = dados_ev.tipo_evento or tipo_ev
                    seq_ev = dados_ev.sequencia or seq_ev
                    data_ev = dados_ev.data_evento or data_ev
                    desc_ev = dados_ev.descricao
                    prot_ev = dados_ev.protocolo
                except ErroParserXML:
                    pass

                if chave:
                    cur_ev = conn.execute(
                        """
                        INSERT OR IGNORE INTO eventos_nota (
                            ambiente, chave_acesso, tipo_evento, sequencia,
                            data_evento, descricao, protocolo, documento_dfe_id, aplicado, criado_em
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            ambiente,
                            chave,
                            tipo_ev,
                            seq_ev,
                            data_ev,
                            desc_ev,
                            prot_ev,
                            doc_dfe_id,
                            agora,
                        ),
                    )
                    if cur_ev.rowcount > 0:
                        eventos_processados += 1

                    existe_nota = conn.execute(
                        "SELECT 1 FROM notas_fiscais WHERE ambiente = ? AND chave_acesso = ?",
                        (ambiente, chave),
                    ).fetchone()
                    if existe_nota:
                        _aplicar_eventos_pendentes_na_nota(conn, ambiente, chave, agora)

        # Atualiza cursor de NSU na mesma transação
        conn.execute(
            """
            INSERT INTO controle_nsu (tipo_servico, ambiente, cnpj_consulta, ultimo_nsu, max_nsu, ultima_sincronizacao)
            VALUES ('NFSE', ?, ?, ?, ?, ?)
            ON CONFLICT(tipo_servico, ambiente, cnpj_consulta) DO UPDATE SET
                ultimo_nsu = MAX(controle_nsu.ultimo_nsu, excluded.ultimo_nsu),
                max_nsu = MAX(controle_nsu.max_nsu, excluded.max_nsu),
                ultima_sincronizacao = excluded.ultima_sincronizacao
            """,
            (ambiente, cnpj_consulta, int(novo_ultimo_nsu), int(novo_ultimo_nsu), agora),
        )

    return {
        "documentos_inseridos": docs_inseridos,
        "notas_inseridas": notas_inseridas,
        "eventos_processados": eventos_processados,
        "ultimo_nsu": int(novo_ultimo_nsu),
    }


def iniciar_log_sincronizacao(
    *,
    ambiente: str,
    cnpj_consulta: str,
    nsu_inicial: int,
    caminho_banco: Path | None = None,
) -> int:
    """Cria registro inicial no histórico de sincronizações e retorna o ID."""
    agora = datetime.now(timezone.utc).isoformat()
    with obter_conexao(caminho_banco) as conn:
        cur = conn.execute(
            """
            INSERT INTO log_sincronizacao (
                tipo_servico, ambiente, cnpj_consulta, inicio_em, nsu_inicial, nsu_final,
                documentos_baixados, notas_inseridas, eventos_processados, status, mensagem
            )
            VALUES ('NFSE', ?, ?, ?, ?, ?, 0, 0, 0, 'EM_ANDAMENTO', 'Sincronização iniciada.')
            """,
            (ambiente, cnpj_consulta, agora, int(nsu_inicial), int(nsu_inicial)),
        )
        return int(cur.lastrowid)


def finalizar_log_sincronizacao(
    *,
    log_id: int,
    nsu_final: int,
    documentos_baixados: int,
    notas_inseridas: int,
    eventos_processados: int,
    status: str,
    mensagem: str,
    caminho_banco: Path | None = None,
) -> None:
    """Atualiza o registro de histórico ao concluir, interromper ou falhar."""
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
                mensagem,
                int(log_id),
            ),
        )


def listar_historico_sincronizacao(
    limite: int = 30,
    caminho_banco: Path | None = None,
) -> list[dict]:
    """Retorna o histórico das sincronizações mais recentes."""
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            """
            SELECT id, ambiente, cnpj_consulta, inicio_em, fim_em,
                   nsu_inicial, nsu_final, documentos_baixados,
                   notas_inseridas, eventos_processados, status, mensagem
            FROM log_sincronizacao
            WHERE tipo_servico = 'NFSE'
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(limite),),
        ).fetchall()
    return [dict(r) for r in rows]


def obter_contadores_banco(
    ambiente: str,
    caminho_banco: Path | None = None,
) -> dict:
    """Retorna totais de documentos DF-e, notas e eventos armazenados no ambiente."""
    with obter_conexao(caminho_banco) as conn:
        total_dfe = conn.execute(
            "SELECT COUNT(*) AS c FROM documentos_dfe WHERE tipo_servico = 'NFSE' AND ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_notas = conn.execute(
            "SELECT COUNT(*) AS c FROM notas_fiscais WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
        total_eventos = conn.execute(
            "SELECT COUNT(*) AS c FROM eventos_nota WHERE ambiente = ?",
            (ambiente,),
        ).fetchone()["c"]
    return {
        "total_dfe": int(total_dfe),
        "total_notas": int(total_notas),
        "total_eventos": int(total_eventos),
    }


def reprocessar_documentos_ambiente(
    ambiente: str,
    caminho_banco: Path | None = None,
) -> dict:
    """Reprocessa todos os XMLs originais de documentos_dfe do ambiente, atualizando notas e eventos."""
    agora = datetime.now(timezone.utc).isoformat()
    notas_atualizadas = 0
    eventos_reaplicados = 0

    with obter_conexao(caminho_banco) as conn:
        cnpjs_empresa, raiz_empresa = _obter_contexto_empresas(conn, "")
        docs = conn.execute(
            """
            SELECT id, cnpj_consulta, nsu, chave_acesso, tipo_documento, tipo_evento, xml_original, data_recebimento
            FROM documentos_dfe
            WHERE tipo_servico = 'NFSE' AND ambiente = ?
            ORDER BY id ASC
            """,
            (ambiente,),
        ).fetchall()

        for d in docs:
            cnpjs_locais = set(cnpjs_empresa)
            if d["cnpj_consulta"]:
                cnpjs_locais.add(str(d["cnpj_consulta"]))
            raiz_local = raiz_empresa or (str(d["cnpj_consulta"])[:8] if d["cnpj_consulta"] else None)

            tipo_doc = str(d["tipo_documento"] or "").upper()
            chave = str(d["chave_acesso"] or "").strip()

            if tipo_doc == "NFSE":
                _, chave_final = _upsert_nota_from_xml(
                    conn,
                    ambiente=ambiente,
                    chave_fallback=chave,
                    xml_original=decifrar_xml(str(d["xml_original"])),
                    doc_dfe_id=int(d["id"]),
                    cnpjs_empresa=cnpjs_locais,
                    raiz_empresa=raiz_local,
                    agora=agora,
                )
                if chave_final:
                    notas_atualizadas += 1
                    eventos_reaplicados += _aplicar_eventos_pendentes_na_nota(
                        conn, ambiente, chave_final, agora
                    )

        # Reaplica eventos existentes em notas já gravadas
        conn.execute("UPDATE eventos_nota SET aplicado = 0 WHERE ambiente = ?", (ambiente,))
        chaves = conn.execute(
            "SELECT DISTINCT chave_acesso FROM notas_fiscais WHERE ambiente = ?",
            (ambiente,),
        ).fetchall()
        for c in chaves:
            eventos_reaplicados += _aplicar_eventos_pendentes_na_nota(
                conn, ambiente, str(c["chave_acesso"]), agora
            )

    return {
        "notas_atualizadas": notas_atualizadas,
        "eventos_reaplicados": eventos_reaplicados,
    }
