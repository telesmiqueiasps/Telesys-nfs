"""Importador recursivo da pasta de XMLs de CT-e do ERP principal (ex.: Tempus CTe-XML)."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.cte_repo import (
    finalizar_log_sync_cte,
    indexar_xml_cte_na_conexao,
    iniciar_log_sync_cte,
    obter_cnpjs_empresa_ativos,
)
from telesys_nfse.cte.parser_cte import detectar_tipo_xml_cte
from telesys_nfse.seguranca.cofre_local import cifrar_xml


def _corresponde_filtro_pasta(caminho_dir: Path, raiz: Path, ano_filtro: int | None, mes_filtro: int | None) -> bool:
    if ano_filtro is None and mes_filtro is None:
        return True
    try:
        rel = caminho_dir.relative_to(raiz)
    except ValueError:
        return True
    partes = rel.parts
    if not partes:
        return True

    if ano_filtro is not None:
        ano_str = str(ano_filtro)
        for p in partes:
            if re.fullmatch(r"\d{4}", p) and p != ano_str:
                return False

    if mes_filtro is not None:
        mes_2 = f"{mes_filtro:02d}"
        for p in partes:
            m = re.match(r"^(\d{2})(?:[-_ ].*)?$", p)
            if m and not re.fullmatch(r"\d{4}", p) and len(p) >= 2:
                # Só trata como pasta de mês se tiver hífen/nome (ex.: 12-Dez) ou se o pai for um ano 4 dígitos
                idx = partes.index(p)
                pai_eh_ano = idx > 0 and re.fullmatch(r"\d{4}", partes[idx - 1]) is not None
                if ("-" in p or pai_eh_ano) and m.group(1) != mes_2:
                    return False
    return True


def importar_pasta_erp_cte(
    *,
    pasta_raiz: str | Path,
    ambiente: str = "producao",
    cnpj_referencia: str = "IMPORTACAO_ERP",
    ano_filtro: int | None = None,
    mes_filtro: int | None = None,
    caminho_banco: Path | None = None,
) -> dict:
    """Importa recursivamente XMLs de CT-e e eventos de uma pasta local ou rede UNC (somente leitura)."""
    raiz = Path(str(pasta_raiz).strip())
    if not raiz.exists() or not raiz.is_dir():
        raise FileNotFoundError(f"Pasta de XMLs de CT-e não encontrada ou inacessível: {raiz}")

    arquivos_xml: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(raiz):
        atual = Path(dirpath)
        # Poda subpastas que não batem com ano/mês para acelerar leitura em rede UNC
        dirnames[:] = [
            d for d in dirnames if _corresponde_filtro_pasta(atual / d, raiz, ano_filtro, mes_filtro)
        ]
        for nome in filenames:
            if nome.lower().endswith(".xml"):
                arquivos_xml.append(atual / nome)

    log_id = iniciar_log_sync_cte(
        ambiente=ambiente,
        cnpj_consulta=cnpj_referencia,
        nsu_inicial=0,
        caminho_banco=caminho_banco,
    )

    cnpjs_empresa = obter_cnpjs_empresa_ativos(caminho_banco)
    agora = datetime.now(timezone.utc).isoformat()
    total_lidos = 0
    ja_existentes = 0
    ignorados_nao_cte = 0
    ctes_importados = 0
    eventos_importados = 0
    outros_modelos = 0
    erros = 0

    try:
        with obter_conexao(caminho_banco) as conn:
            hashes_existentes = {
                r["hash_xml"]
                for r in conn.execute(
                    "SELECT hash_xml FROM documentos_dfe WHERE tipo_servico = 'CTE' AND ambiente = ?",
                    (ambiente,),
                ).fetchall()
            }
            min_nsu_row = conn.execute(
                """
                SELECT COALESCE(MIN(nsu), 0) AS m
                FROM documentos_dfe
                WHERE tipo_servico = 'CTE' AND ambiente = ? AND cnpj_consulta = ?
                """,
                (ambiente, cnpj_referencia),
            ).fetchone()
            proximo_nsu_neg = min(0, int(min_nsu_row["m"])) - 1

            for arq in arquivos_xml:
                total_lidos += 1
                try:
                    bruto = arq.read_bytes()
                    xml_str = bruto.decode("utf-8-sig", errors="replace").strip()
                except Exception:
                    erros += 1
                    continue

                tipo = detectar_tipo_xml_cte(xml_str)
                if tipo == "OUTRO":
                    ignorados_nao_cte += 1
                    continue

                h = hashlib.sha256(xml_str.encode("utf-8")).hexdigest()
                if h in hashes_existentes:
                    ja_existentes += 1
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO documentos_dfe (
                        tipo_servico, ambiente, cnpj_consulta, nsu, chave_acesso,
                        tipo_documento, tipo_evento, schema_xml, conteudo_tipo,
                        xml_original, hash_xml, data_recebimento
                    )
                    VALUES ('CTE', ?, ?, ?, NULL, ?, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        ambiente,
                        cnpj_referencia,
                        proximo_nsu_neg,
                        tipo,
                        "importacao_pasta_erp",
                        tipo,
                        cifrar_xml(xml_str),
                        h,
                        agora,
                    ),
                )
                dfe_id = int(cur.lastrowid)
                proximo_nsu_neg -= 1
                hashes_existentes.add(h)

                res_idx = indexar_xml_cte_na_conexao(
                    conn,
                    ambiente=ambiente,
                    documento_dfe_id=dfe_id,
                    xml_original=xml_str,
                    cnpjs_empresa=cnpjs_empresa,
                )
                if res_idx["tipo"] == "CTE":
                    ctes_importados += 1
                    if res_idx.get("modelo") and res_idx["modelo"] != "57":
                        outros_modelos += 1
                elif res_idx["tipo"] == "EVENTO":
                    eventos_importados += 1

        msg = (
            f"Importação concluída: {ctes_importados} CT-e(s) e {eventos_importados} evento(s) novos "
            f"({ja_existentes} já existentes, {ignorados_nao_cte} outros XMLs ignorados)."
        )
        if outros_modelos > 0:
            msg += f" Atenção: {outros_modelos} documento(s) de modelo diferente de 57 (CT-e OS/GTV-e) foram preservados."

        finalizar_log_sync_cte(
            log_id=log_id,
            nsu_final=0,
            documentos_baixados=ctes_importados + eventos_importados,
            notas_inseridas=ctes_importados,
            eventos_processados=eventos_importados,
            status="CONCLUIDO",
            ultimo_cstat="ERP",
            mensagem=msg,
            caminho_banco=caminho_banco,
        )
        return {
            "pasta_raiz": str(raiz),
            "ambiente": ambiente,
            "arquivos_lidos": total_lidos,
            "ctes_importados": ctes_importados,
            "eventos_importados": eventos_importados,
            "ja_existentes": ja_existentes,
            "ignorados_nao_cte": ignorados_nao_cte,
            "outros_modelos": outros_modelos,
            "erros": erros,
            "mensagem": msg,
        }
    except Exception as exc:
        finalizar_log_sync_cte(
            log_id=log_id,
            nsu_final=0,
            documentos_baixados=ctes_importados + eventos_importados,
            notas_inseridas=ctes_importados,
            eventos_processados=eventos_importados,
            status="ERRO",
            mensagem=f"Erro ao importar pasta CT-e: {exc}",
            caminho_banco=caminho_banco,
        )
        raise
