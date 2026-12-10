"""Atualização automática de pastas XML do ERP (ao iniciar e sob demanda por usuário comum)."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.cte.importador_pasta import importar_pasta_erp_cte
from telesys_nfse.nfe.importador_pasta import importar_pasta_erp_nfe

_LOCK_ATUALIZACAO_ERP = threading.Lock()


def calcular_periodos_inicializacao(hoje: date | None = None) -> list[tuple[int, int]]:
    """Retorna os meses a verificar ao abrir o sistema (mês atual + anterior nos primeiros 7 dias)."""
    ref = hoje or date.today()
    periodos: list[tuple[int, int]] = [(ref.year, ref.month)]
    if ref.day <= 7:
        if ref.month == 1:
            periodos.append((ref.year - 1, 12))
        else:
            periodos.append((ref.year, ref.month - 1))
    return periodos


def atualizar_pasta_usuario(
    tipo_doc: str,
    *,
    ano: int | None = None,
    mes: int | None = None,
    caminho_banco: Path | None = None,
    hoje: date | None = None,
) -> dict:
    """Atualiza NF-e ou CT-e usando exclusivamente a pasta configurada pelo administrador."""
    tipo = tipo_doc.strip().upper()
    if tipo not in ("NFE", "CTE"):
        raise ValueError("Tipo de documento inválido para atualização de pasta ERP.")

    configs = obter_todas_configuracoes(caminho_banco)
    cnpj_ref = configs.get("cert_cnpj") or "IMPORTACAO_ERP"
    ref = hoje or date.today()

    if ano is None and mes is None:
        ano_alvo: int | None = ref.year
        mes_alvo: int | None = ref.month
    else:
        ano_alvo = ano
        mes_alvo = mes

    if tipo == "NFE":
        pasta = (configs.get("pasta_xml_nfe") or "").strip()
        ambiente = (configs.get("ambiente_nfe") or "homologacao").strip()
        if not pasta:
            raise ValueError(
                "A pasta de XMLs de NF-e do ERP ainda não foi configurada pelo administrador."
            )
    else:
        pasta = (configs.get("pasta_xml_cte") or "").strip()
        ambiente = (configs.get("ambiente_cte") or "homologacao").strip()
        if not pasta:
            raise ValueError(
                "A pasta de XMLs de CT-e do ERP ainda não foi configurada pelo administrador."
            )

    with _LOCK_ATUALIZACAO_ERP:
        if tipo == "NFE":
            res = importar_pasta_erp_nfe(
                pasta_raiz=pasta,
                ambiente=ambiente,
                cnpj_referencia=cnpj_ref,
                ano_filtro=ano_alvo,
                mes_filtro=mes_alvo,
                caminho_banco=caminho_banco,
            )
            novas = int(res.get("notas_importadas", 0))
            eventos = int(res.get("eventos_importados", 0))
            lidos = int(res.get("arquivos_lidos", 0))
            rotulo = "NF-e"
        else:
            res = importar_pasta_erp_cte(
                pasta_raiz=pasta,
                ambiente=ambiente,
                cnpj_referencia=cnpj_ref,
                ano_filtro=ano_alvo,
                mes_filtro=mes_alvo,
                caminho_banco=caminho_banco,
            )
            novas = int(res.get("ctes_importados", 0))
            eventos = int(res.get("eventos_importados", 0))
            lidos = int(res.get("arquivos_lidos", 0))
            rotulo = "CT-e"

    if novas > 0 or eventos > 0:
        partes = []
        if novas > 0:
            partes.append(f"{novas} novo(s) {rotulo}")
        if eventos > 0:
            partes.append(f"{eventos} evento(s)")
        mensagem = f"Atualizado: {' e '.join(partes)} importado(s) da pasta do ERP."
    else:
        mensagem = f"Tudo atualizado — nenhum {rotulo} novo encontrado na pasta."

    return {
        "tipo_doc": tipo,
        "ambiente": ambiente,
        "ano": ano_alvo,
        "mes": mes_alvo,
        "arquivos_lidos": lidos,
        "novas_notas": novas,
        "novos_eventos": eventos,
        "mensagem": mensagem,
    }


def sincronizar_erp_ao_iniciar(
    *,
    caminho_banco: Path | None = None,
    hoje: date | None = None,
) -> dict:
    """Sincroniza silenciosamente NF-e e CT-e das pastas configuradas ao abrir o sistema."""
    configs = obter_todas_configuracoes(caminho_banco)
    cnpj_ref = configs.get("cert_cnpj") or "IMPORTACAO_ERP"
    periodos = calcular_periodos_inicializacao(hoje)

    pasta_nfe = (configs.get("pasta_xml_nfe") or "").strip()
    amb_nfe = (configs.get("ambiente_nfe") or "homologacao").strip()
    pasta_cte = (configs.get("pasta_xml_cte") or "").strip()
    amb_cte = (configs.get("ambiente_cte") or "homologacao").strip()

    resumo_nfe = {"status": "NAO_CONFIGURADO", "novas_notas": 0, "novos_eventos": 0}
    resumo_cte = {"status": "NAO_CONFIGURADO", "novas_notas": 0, "novos_eventos": 0}

    with _LOCK_ATUALIZACAO_ERP:
        if pasta_nfe:
            try:
                novas_nfe = 0
                ev_nfe = 0
                for ano, mes in periodos:
                    r = importar_pasta_erp_nfe(
                        pasta_raiz=pasta_nfe,
                        ambiente=amb_nfe,
                        cnpj_referencia=cnpj_ref,
                        ano_filtro=ano,
                        mes_filtro=mes,
                        caminho_banco=caminho_banco,
                    )
                    novas_nfe += int(r.get("notas_importadas", 0))
                    ev_nfe += int(r.get("eventos_importados", 0))
                resumo_nfe = {
                    "status": "OK",
                    "ambiente": amb_nfe,
                    "novas_notas": novas_nfe,
                    "novos_eventos": ev_nfe,
                }
            except (FileNotFoundError, OSError):
                resumo_nfe = {"status": "INDISPONIVEL", "novas_notas": 0, "novos_eventos": 0}

        if pasta_cte:
            try:
                novas_cte = 0
                ev_cte = 0
                for ano, mes in periodos:
                    r = importar_pasta_erp_cte(
                        pasta_raiz=pasta_cte,
                        ambiente=amb_cte,
                        cnpj_referencia=cnpj_ref,
                        ano_filtro=ano,
                        mes_filtro=mes,
                        caminho_banco=caminho_banco,
                    )
                    novas_cte += int(r.get("ctes_importados", 0))
                    ev_cte += int(r.get("eventos_importados", 0))
                resumo_cte = {
                    "status": "OK",
                    "ambiente": amb_cte,
                    "novas_notas": novas_cte,
                    "novos_eventos": ev_cte,
                }
            except (FileNotFoundError, OSError):
                resumo_cte = {"status": "INDISPONIVEL", "novas_notas": 0, "novos_eventos": 0}

    total_notas = resumo_nfe["novas_notas"] + resumo_cte["novas_notas"]
    total_eventos = resumo_nfe["novos_eventos"] + resumo_cte["novos_eventos"]

    partes = []
    if resumo_nfe["novas_notas"] > 0:
        partes.append(f"{resumo_nfe['novas_notas']} NF-e(s)")
    if resumo_cte["novas_notas"] > 0:
        partes.append(f"{resumo_cte['novas_notas']} CT-e(s)")
    if total_eventos > 0:
        partes.append(f"{total_eventos} evento(s)")

    mensagem = (
        f"Sincronização automática ao abrir: {', '.join(partes)} importado(s) da pasta do ERP."
        if partes
        else "Pastas do ERP verificadas ao abrir — nenhuma nota nova."
    )

    return {
        "executado": bool(pasta_nfe or pasta_cte),
        "periodos": [{"ano": a, "mes": m} for a, m in periodos],
        "total_novas_notas": total_notas,
        "total_novos_eventos": total_eventos,
        "nfe": resumo_nfe,
        "cte": resumo_cte,
        "mensagem": mensagem,
    }
