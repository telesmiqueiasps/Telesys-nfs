"""Importador recursivo de pasta de XMLs NF-e (suporta caminhos UNC de rede do ERP principal)."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.nfe_repo import (
    finalizar_log_sync_nfe,
    indexar_xml_nfe_na_conexao,
    iniciar_log_sync_nfe,
)
from telesys_nfse.nfe.parser_nfe import detectar_tipo_xml_nfe
from telesys_nfse.seguranca.cofre_local import cifrar_xml


def _coletar_arquivos_xml(
    pasta_raiz: Path,
    *,
    ano_filtro: int | None = None,
    mes_filtro: int | None = None,
) -> list[Path]:
    """Percorre recursivamente a pasta (ex.: \\\\IP\\tempus\\NFe\\NFe-XML\\<CNPJ>\\2026\\12-Dez\\09)."""
    alvos_busca: list[Path] = []
    possui_subpastas_ano = False

    if ano_filtro:
        ano_str = str(int(ano_filtro))
        # Verifica se <raiz>/<ano> existe direto ou um nível abaixo (<raiz>/<cnpj>/<ano>)
        direto = pasta_raiz / ano_str
        if direto.is_dir():
            alvos_busca.append(direto)
            possui_subpastas_ano = True
        else:
            try:
                for sub in pasta_raiz.iterdir():
                    if not sub.is_dir():
                        continue
                    if re.fullmatch(r"\d{4}", sub.name):
                        possui_subpastas_ano = True
                    elif (sub / ano_str).is_dir():
                        alvos_busca.append(sub / ano_str)
                        possui_subpastas_ano = True
                    else:
                        # Verifica se sub (<cnpj>) contém pastas de outros anos (ex.: 2025, 2026)
                        try:
                            if any(
                                neto.is_dir() and re.fullmatch(r"\d{4}", neto.name)
                                for neto in sub.iterdir()
                            ):
                                possui_subpastas_ano = True
                        except OSError:
                            pass
            except OSError:
                pass

        if not alvos_busca:
            # Se a árvore já é organizada por ano, mas o ano filtrado ainda não existe, não varre outros anos
            if possui_subpastas_ano:
                return []
            alvos_busca = [pasta_raiz]
    else:
        alvos_busca = [pasta_raiz]

    # Se mes_filtro informado (ex.: 12), filtra subpastas começando com "12" (ex.: "12-Dez" ou "12")
    mes_prefixo = f"{int(mes_filtro):02d}" if mes_filtro else None
    arquivos: list[Path] = []

    for base in alvos_busca:
        if mes_prefixo and base.name == str(ano_filtro or ""):
            subpastas_mes = []
            possui_subpastas_mes = False
            try:
                for sub in base.iterdir():
                    if not sub.is_dir():
                        continue
                    if re.match(r"^\d{2}(?:[-_ ].*)?$", sub.name):
                        possui_subpastas_mes = True
                        if sub.name.startswith(mes_prefixo):
                            subpastas_mes.append(sub)
            except OSError:
                pass
            if subpastas_mes:
                raizes_mes = subpastas_mes
            elif possui_subpastas_mes:
                # A pasta do ano já tem subpastas de meses, mas ainda não existe a do mês pedido
                continue
            else:
                raizes_mes = [base]
        else:
            raizes_mes = [base]

        for r in raizes_mes:
            for dirpath, _dirnames, filenames in os.walk(str(r)):
                for nome in filenames:
                    if nome.lower().endswith(".xml"):
                        arquivos.append(Path(dirpath) / nome)

    return arquivos


def importar_pasta_erp_nfe(
    *,
    pasta_raiz: str | Path,
    ambiente: str = "producao",
    cnpj_referencia: str = "IMPORTACAO_ERP",
    ano_filtro: int | None = None,
    mes_filtro: int | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Lê recursivamente XMLs de NF-e da pasta do ERP principal (local ou UNC) sem duplicar."""
    caminho = Path(str(pasta_raiz).strip())
    if not str(pasta_raiz).strip() or not caminho.exists() or not caminho.is_dir():
        raise FileNotFoundError(
            f"Pasta de XMLs não encontrada ou inacessível: '{pasta_raiz}'. "
            "Verifique o caminho de rede e as permissões de acesso."
        )

    log_id = iniciar_log_sync_nfe(
        ambiente=ambiente,
        cnpj_consulta=cnpj_referencia,
        nsu_inicial=0,
        caminho_banco=caminho_banco,
    )

    arquivos = _coletar_arquivos_xml(caminho, ano_filtro=ano_filtro, mes_filtro=mes_filtro)
    lidos = 0
    novos_docs = 0
    notas_importadas = 0
    eventos_importados = 0
    ignorados = 0
    erros = 0

    try:
        agora = datetime.now(timezone.utc).isoformat()
        with obter_conexao(caminho_banco) as conn:
            hashes_existentes = {
                str(r["hash_xml"])
                for r in conn.execute(
                    "SELECT hash_xml FROM documentos_dfe WHERE tipo_servico = 'NFE' AND ambiente = ?",
                    (ambiente,),
                ).fetchall()
            }
            # Usa NSUs negativos sequenciais exclusivos para arquivos importados via pasta
            # (não colidem nunca com os NSUs positivos 1..N do NFeDistribuicaoDFe!)
            row_min = conn.execute(
                """
                SELECT COALESCE(MIN(nsu), 0) AS m
                FROM documentos_dfe
                WHERE tipo_servico = 'NFE' AND ambiente = ? AND nsu < 0
                """,
                (ambiente,),
            ).fetchone()
            proximo_nsu_neg = int(row_min["m"]) - 1

            for arq in arquivos:
                lidos += 1
                try:
                    xml_texto = arq.read_text(encoding="utf-8-sig", errors="replace").strip()
                except OSError:
                    erros += 1
                    continue

                if not xml_texto:
                    ignorados += 1
                    continue

                xml_hash = hashlib.sha256(xml_texto.encode("utf-8")).hexdigest()
                if xml_hash in hashes_existentes:
                    ignorados += 1
                    continue

                tipo = detectar_tipo_xml_nfe(xml_texto)
                if tipo == "IGNORAR":
                    ignorados += 1
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO documentos_dfe (
                        tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso,
                        tipo_documento, schema_xml, conteudo_tipo,
                        xml_original, hash_xml, data_recebimento
                    )
                    VALUES ('NFE', ?, ?, ?, NULL, ?, 'IMPORTACAO_PASTA', ?, ?, ?, ?)
                    """,
                    (
                        ambiente,
                        cnpj_referencia,
                        proximo_nsu_neg,
                        tipo,
                        tipo,
                        cifrar_xml(xml_texto),
                        xml_hash,
                        agora,
                    ),
                )
                doc_dfe_id = int(cur.lastrowid)
                proximo_nsu_neg -= 1
                hashes_existentes.add(xml_hash)
                novos_docs += 1

                tipo_idx, chave_idx = indexar_xml_nfe_na_conexao(
                    conn,
                    ambiente=ambiente,
                    xml_original=xml_texto,
                    doc_dfe_id=doc_dfe_id,
                    agora=agora,
                )
                if chave_idx:
                    conn.execute(
                        "UPDATE documentos_dfe SET chave_acesso = ? WHERE id = ?",
                        (chave_idx, doc_dfe_id),
                    )
                if tipo_idx in ("RESUMO", "COMPLETA"):
                    notas_importadas += 1
                elif tipo_idx == "EVENTO":
                    eventos_importados += 1

        msg = (
            f"Importação da pasta concluída: {lidos} XML(s) verificado(s), "
            f"{notas_importadas} NF-e(s) e {eventos_importados} evento(s) novos "
            f"({ignorados} já existentes/ignorados)."
        )
        finalizar_log_sync_nfe(
            log_id=log_id,
            nsu_final=0,
            documentos_baixados=novos_docs,
            notas_inseridas=notas_importadas,
            eventos_processados=eventos_importados,
            status="IMPORTACAO_PASTA",
            mensagem=msg,
            caminho_banco=caminho_banco,
        )
        return {
            "arquivos_verificados": lidos,
            "documentos_novos": novos_docs,
            "notas_importadas": notas_importadas,
            "eventos_importados": eventos_importados,
            "ignorados": ignorados,
            "erros": erros,
            "mensagem": msg,
        }
    except Exception as exc:
        finalizar_log_sync_nfe(
            log_id=log_id,
            nsu_final=0,
            documentos_baixados=novos_docs,
            notas_inseridas=notas_importadas,
            eventos_processados=eventos_importados,
            status="ERRO",
            mensagem=f"Erro ao importar pasta: {exc}",
            caminho_banco=caminho_banco,
        )
        raise
