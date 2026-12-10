"""Rotas da API para consulta, filtros, seleção em lote, resumo anual e visualização de NFS-e."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from telesys_nfse.api.dependencias import exigir_permissao, verificar_token_sessao
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.nota_repo import (
    FiltroNotas,
    consultar_notas,
    listar_ids_filtrados,
    obter_nota_detalhada,
    obter_resumo_anual,
)
from telesys_nfse.banco.repositorios.sync_repo import reprocessar_documentos_ambiente
from telesys_nfse.config import AMBIENTES_VALIDOS

router = APIRouter(
    prefix="/api/notas",
    tags=["notas"],
    dependencies=[Depends(verificar_token_sessao), Depends(exigir_permissao("notas", "painel"))],
)


def _construir_filtro(
    request: Request,
    *,
    ambiente: str | None,
    visao: str,
    tipo_data: str,
    mes_ano: str | None,
    data_inicio: str | None,
    data_fim: str | None,
    busca: str | None,
    prestador: str | None,
    numero: str | None,
    chave_acesso: str | None,
    municipio: str | None,
    valor_min: float | None,
    valor_max: float | None,
    situacao: str | None,
    iss_retido: str | None,
    ordenar_por: str,
    direcao: str,
    pagina: int = 1,
    por_pagina: int = 25,
) -> FiltroNotas:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    amb = ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if amb not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")

    return FiltroNotas(
        ambiente=amb,
        visao=visao,
        tipo_data=tipo_data,
        mes_ano=mes_ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
        busca=busca,
        prestador=prestador,
        numero=numero,
        chave_acesso=chave_acesso,
        municipio=municipio,
        valor_min=valor_min,
        valor_max=valor_max,
        situacao=situacao,
        iss_retido=iss_retido,
        ordenar_por=ordenar_por,
        direcao=direcao,
        pagina=pagina,
        por_pagina=por_pagina,
    )


@router.get("")
def listar_notas(
    request: Request,
    ambiente: str | None = Query(default=None),
    visao: str = Query(default="recebidas"),
    tipo_data: str = Query(default="competencia"),
    mes_ano: str | None = Query(default=None),
    data_inicio: str | None = Query(default=None),
    data_fim: str | None = Query(default=None),
    busca: str | None = Query(default=None),
    prestador: str | None = Query(default=None),
    numero: str | None = Query(default=None),
    chave_acesso: str | None = Query(default=None),
    municipio: str | None = Query(default=None),
    valor_min: float | None = Query(default=None),
    valor_max: float | None = Query(default=None),
    situacao: str | None = Query(default=None),
    iss_retido: str | None = Query(default=None),
    ordenar_por: str = Query(default="competencia"),
    direcao: str = Query(default="desc"),
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=25, ge=1, le=200),
) -> dict:
    filtro = _construir_filtro(
        request,
        ambiente=ambiente,
        visao=visao,
        tipo_data=tipo_data,
        mes_ano=mes_ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
        busca=busca,
        prestador=prestador,
        numero=numero,
        chave_acesso=chave_acesso,
        municipio=municipio,
        valor_min=valor_min,
        valor_max=valor_max,
        situacao=situacao,
        iss_retido=iss_retido,
        ordenar_por=ordenar_por,
        direcao=direcao,
        pagina=pagina,
        por_pagina=por_pagina,
    )
    resultado = consultar_notas(filtro, request.app.state.caminho_banco)
    resultado["ambiente"] = filtro.ambiente
    return resultado


@router.get("/resumo-anual")
def consultar_resumo_anual(
    request: Request,
    ambiente: str | None = Query(default=None),
    ano: int | None = Query(default=None),
    visao: str = Query(default="recebidas"),
    tipo_data: str = Query(default="competencia"),
    situacao: str | None = Query(default=None),
) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    amb = ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if amb not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")
    ano_consulta = ano or datetime.now().year
    return obter_resumo_anual(
        ambiente=amb,
        ano=ano_consulta,
        visao=visao,
        tipo_data=tipo_data,
        situacao=situacao,
        caminho_banco=caminho_banco,
    )


@router.get("/ids")
def obter_todos_ids_do_filtro(
    request: Request,
    ambiente: str | None = Query(default=None),
    visao: str = Query(default="recebidas"),
    tipo_data: str = Query(default="competencia"),
    mes_ano: str | None = Query(default=None),
    data_inicio: str | None = Query(default=None),
    data_fim: str | None = Query(default=None),
    busca: str | None = Query(default=None),
    prestador: str | None = Query(default=None),
    numero: str | None = Query(default=None),
    chave_acesso: str | None = Query(default=None),
    municipio: str | None = Query(default=None),
    valor_min: float | None = Query(default=None),
    valor_max: float | None = Query(default=None),
    situacao: str | None = Query(default=None),
    iss_retido: str | None = Query(default=None),
    ordenar_por: str = Query(default="competencia"),
    direcao: str = Query(default="desc"),
) -> dict:
    filtro = _construir_filtro(
        request,
        ambiente=ambiente,
        visao=visao,
        tipo_data=tipo_data,
        mes_ano=mes_ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
        busca=busca,
        prestador=prestador,
        numero=numero,
        chave_acesso=chave_acesso,
        municipio=municipio,
        valor_min=valor_min,
        valor_max=valor_max,
        situacao=situacao,
        iss_retido=iss_retido,
        ordenar_por=ordenar_por,
        direcao=direcao,
    )
    ids = listar_ids_filtrados(filtro, request.app.state.caminho_banco)
    return {"ids": ids, "total": len(ids)}


@router.post("/reprocessar", dependencies=[Depends(exigir_permissao("configuracoes"))])
def reprocessar_xmls(
    request: Request,
    ambiente: str | None = Query(default=None),
) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    amb = ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if amb not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")
    res = reprocessar_documentos_ambiente(amb, caminho_banco)
    return {
        "mensagem": f"Reprocessamento concluído: {res['notas_atualizadas']} nota(s) atualizada(s).",
        **res,
    }


@router.get("/{nota_id}")
def detalhar_nota(nota_id: int, request: Request) -> dict:
    detalhes = obter_nota_detalhada(nota_id, request.app.state.caminho_banco)
    if not detalhes:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nota fiscal não encontrada.")
    return detalhes
