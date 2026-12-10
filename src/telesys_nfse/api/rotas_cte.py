"""Rotas da API para CT-e (modelo 57): sincronização distNSU, importação de pasta ERP e consultas."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import exigir_permissao, verificar_token_sessao
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.cte_repo import (
    FiltroCTe,
    consultar_cte_notas,
    limpar_cte_ambiente,
    listar_cursores_cte,
    listar_historico_sync_cte,
    listar_ids_cte_filtrados,
    obter_contadores_cte,
    obter_cte_detalhada,
    obter_resumo_anual_cte,
)
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, listar_empresas, normalizar_cnpj
from telesys_nfse.certificado.cofre import CofreSenhas
from telesys_nfse.config import AMBIENTES_CTE_VALIDOS
from telesys_nfse.cte.importador_pasta import importar_pasta_erp_cte
from telesys_nfse.nfe.atualizador_erp import atualizar_pasta_usuario
from telesys_nfse.cte.parser_cte import ErroParserCTe
from telesys_nfse.cte.sincronizador_cte import GerenciadorSyncCTe
from telesys_nfse.exportacao.cte_export import (
    gerar_excel_cte_bytes,
    gerar_zip_xmls_cte_bytes,
    sugerir_nome_excel_cte,
    sugerir_nome_zip_cte,
)
from telesys_nfse.pdf.dacte import gerar_dacte_pdf_bytes
from telesys_nfse.pdf.lote_cte import GerenciadorPdfLoteCTe, OpcoesLoteCTe

router = APIRouter(
    prefix="/api/cte",
    tags=["cte"],
    dependencies=[Depends(verificar_token_sessao)],
)


class IniciarSyncCTePayload(BaseModel):
    ambiente: str | None = None
    cnpj_consulta: str | None = None


class ImportarPastaCTePayload(BaseModel):
    pasta_raiz: str | None = None
    ambiente: str | None = None
    ano: int | None = None
    mes: int | None = None


class AtualizarPastaCTeUsuarioPayload(BaseModel):
    ano: int | None = None
    mes: int | None = None


class LimparCTePayload(BaseModel):
    ambiente: str | None = None


def _resolver_ambiente_cte(request: Request, ambiente: str | None) -> str:
    configs = obter_todas_configuracoes(request.app.state.caminho_banco)
    amb = ambiente or configs.get("ambiente_cte", "homologacao")
    if amb not in AMBIENTES_CTE_VALIDOS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ambiente CT-e inválido. Escolha 'homologacao' ou 'producao'.",
        )
    return amb


@router.get("/sincronizacao/status", dependencies=[Depends(exigir_permissao("sincronizacao", "nfe", "painel"))])
def obter_status_sync_cte(
    request: Request,
    ambiente: str | None = Query(default=None),
) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    gerenciador: GerenciadorSyncCTe = request.app.state.gerenciador_sync_cte
    configs = obter_todas_configuracoes(caminho_banco)
    amb = _resolver_ambiente_cte(request, ambiente)

    empresas = listar_empresas(caminho_banco)
    cursores = {c["cnpj_consulta"]: c for c in listar_cursores_cte(amb, caminho_banco)}

    cursores_emp = []
    alerta_60_dias_geral = False
    for emp in empresas:
        cur = cursores.get(emp["cnpj"])
        alerta_60 = bool(cur["alerta_retencao_60_dias"]) if cur else False
        if alerta_60:
            alerta_60_dias_geral = True
        cursores_emp.append(
            {
                "cnpj": emp["cnpj"],
                "cnpj_formatado": emp["cnpj_formatado"],
                "razao_social": emp["razao_social"],
                "tipo": emp["tipo"],
                "ultimo_nsu": cur["ultimo_nsu"] if cur else 0,
                "max_nsu": cur["max_nsu"] if cur else 0,
                "ultima_sincronizacao": cur["ultima_sincronizacao"] if cur else None,
                "proxima_consulta_em": cur["proxima_consulta_em"] if cur else None,
                "bloqueado_consumo_indevido": cur["bloqueado_consumo_indevido"] if cur else False,
                "ultimo_cstat": cur["ultimo_cstat"] if cur else None,
                "dias_sem_sincronizar": cur["dias_sem_sincronizar"] if cur else None,
                "alerta_retencao_60_dias": alerta_60,
            }
        )

    historico = listar_historico_sync_cte(30, caminho_banco)
    for h in historico:
        c = h["cnpj_consulta"]
        h["cnpj_formatado"] = formatar_cnpj(c) if len(c) == 14 else c

    return {
        "ambiente": amb,
        "uf_autor": configs.get("uf_autor", "25"),
        "pasta_xml_cte": configs.get("pasta_xml_cte", ""),
        "alerta_retencao_60_dias": alerta_60_dias_geral,
        "estado": gerenciador.obter_estado(),
        "empresas": cursores_emp,
        "contadores": obter_contadores_cte(amb, caminho_banco),
        "historico": historico,
    }


@router.post("/sincronizacao/iniciar", dependencies=[Depends(exigir_permissao("sincronizacao", "nfe"))])
def iniciar_sync_cte(payload: IniciarSyncCTePayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    cofre: CofreSenhas = request.app.state.cofre_senhas
    gerenciador: GerenciadorSyncCTe = request.app.state.gerenciador_sync_cte
    configs = obter_todas_configuracoes(caminho_banco)
    amb = _resolver_ambiente_cte(request, payload.ambiente)

    caminho_pfx_str = configs.get("cert_caminho", "")
    if not caminho_pfx_str or not Path(caminho_pfx_str).exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhum certificado digital A1 configurado. Configure em Configurações.",
        )
    senha = cofre.obter_senha()
    if not senha:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Senha do certificado não encontrada no Cofre do Windows.",
        )

    empresas = [e for e in listar_empresas(caminho_banco) if e["ativo"]]
    if not empresas:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhuma empresa ativa cadastrada.",
        )

    if payload.cnpj_consulta and payload.cnpj_consulta != "TODOS":
        alvo = normalizar_cnpj(payload.cnpj_consulta)
        cnpjs = [alvo]
    else:
        cnpjs = [e["cnpj"] for e in empresas]

    uf_autor = configs.get("uf_autor", "25")
    try:
        estado = gerenciador.iniciar(
            ambiente=amb,
            uf_autor=uf_autor,
            cnpjs=cnpjs,
            caminho_pfx=Path(caminho_pfx_str),
            senha_pfx=senha,
            caminho_banco=caminho_banco,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return {"mensagem": "Sincronização CT-e iniciada.", "estado": estado}


@router.post("/sincronizacao/interromper", dependencies=[Depends(exigir_permissao("sincronizacao", "nfe"))])
def interromper_sync_cte(request: Request) -> dict:
    gerenciador: GerenciadorSyncCTe = request.app.state.gerenciador_sync_cte
    return gerenciador.solicitar_interrupcao()


@router.post("/importar-pasta", dependencies=[Depends(exigir_permissao("sincronizacao", "nfe"))])
def importar_pasta_cte(payload: ImportarPastaCTePayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    amb = _resolver_ambiente_cte(request, payload.ambiente)
    pasta = (payload.pasta_raiz or "").strip() or configs.get("pasta_xml_cte", "").strip()
    if not pasta:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe ou salve em Configurações a pasta de XMLs de CT-e do ERP principal.",
        )

    cnpj_ref = configs.get("cert_cnpj") or "IMPORTACAO_ERP"
    try:
        return importar_pasta_erp_cte(
            pasta_raiz=pasta,
            ambiente=amb,
            cnpj_referencia=cnpj_ref,
            ano_filtro=payload.ano,
            mes_filtro=payload.mes,
            caminho_banco=caminho_banco,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/atualizar-pasta-usuario", dependencies=[Depends(exigir_permissao("nfe", "notas"))])
def atualizar_pasta_cte_usuario(payload: AtualizarPastaCTeUsuarioPayload, request: Request) -> dict:
    """Permite ao usuário comum atualizar CT-e da pasta oficial do ERP sem alterar configurações."""
    try:
        return atualizar_pasta_usuario(
            "CTE",
            ano=payload.ano,
            mes=payload.mes,
            caminho_banco=request.app.state.caminho_banco,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/limpar", dependencies=[Depends(exigir_permissao("sincronizacao", "nfe", "configuracoes"))])
def limpar_base_cte(payload: LimparCTePayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    amb = _resolver_ambiente_cte(request, payload.ambiente)
    res = limpar_cte_ambiente(amb, caminho_banco)
    res["mensagem"] = (
        f"Limpeza concluída ({amb}): {res['notas_removidas']} CT-e(s), "
        f"{res['eventos_removidos']} evento(s) e {res['documentos_removidos']} XML(s) removidos. "
        "As NFS-e e NF-e não foram alteradas."
    )
    return res


@router.get("/notas", dependencies=[Depends(exigir_permissao("nfe", "notas", "painel"))])
def listar_cte(
    request: Request,
    ambiente: str | None = Query(default=None),
    mes_ano: str | None = Query(default=None),
    data_inicio: str | None = Query(default=None),
    data_fim: str | None = Query(default=None),
    busca: str | None = Query(default=None),
    papel_empresa: str | None = Query(default=None),
    tp_cte: str | None = Query(default=None),
    modal: str | None = Query(default=None),
    uf_inicio: str | None = Query(default=None),
    uf_fim: str | None = Query(default=None),
    situacao: str | None = Query(default=None),
    ordenar_por: str = Query(default="data_emissao"),
    direcao: str = Query(default="desc"),
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=25, ge=1, le=200),
) -> dict:
    amb = _resolver_ambiente_cte(request, ambiente)
    filtro = FiltroCTe(
        ambiente=amb,
        mes_ano=mes_ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
        busca=busca,
        papel_empresa=papel_empresa,
        tp_cte=tp_cte,
        modal=modal,
        uf_inicio=uf_inicio,
        uf_fim=uf_fim,
        situacao=situacao,
        ordenar_por=ordenar_por,
        direcao=direcao,
        pagina=pagina,
        por_pagina=por_pagina,
    )
    return consultar_cte_notas(filtro, request.app.state.caminho_banco)


@router.get("/notas/resumo-anual", dependencies=[Depends(exigir_permissao("nfe", "notas", "painel"))])
def resumo_anual_cte(
    request: Request,
    ambiente: str | None = Query(default=None),
    ano: int | None = Query(default=None),
    situacao: str | None = Query(default=None),
) -> dict:
    amb = _resolver_ambiente_cte(request, ambiente)
    return obter_resumo_anual_cte(
        ambiente=amb,
        ano=ano or datetime.now().year,
        situacao=situacao,
        caminho_banco=request.app.state.caminho_banco,
    )


@router.get("/notas/ids", dependencies=[Depends(exigir_permissao("nfe", "notas"))])
def ids_filtrados_cte(
    request: Request,
    ambiente: str | None = Query(default=None),
    mes_ano: str | None = Query(default=None),
    data_inicio: str | None = Query(default=None),
    data_fim: str | None = Query(default=None),
    busca: str | None = Query(default=None),
    papel_empresa: str | None = Query(default=None),
    tp_cte: str | None = Query(default=None),
    modal: str | None = Query(default=None),
    uf_inicio: str | None = Query(default=None),
    uf_fim: str | None = Query(default=None),
    situacao: str | None = Query(default=None),
    ordenar_por: str = Query(default="data_emissao"),
    direcao: str = Query(default="desc"),
) -> dict:
    amb = _resolver_ambiente_cte(request, ambiente)
    filtro = FiltroCTe(
        ambiente=amb,
        mes_ano=mes_ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
        busca=busca,
        papel_empresa=papel_empresa,
        tp_cte=tp_cte,
        modal=modal,
        uf_inicio=uf_inicio,
        uf_fim=uf_fim,
        situacao=situacao,
        ordenar_por=ordenar_por,
        direcao=direcao,
    )
    ids = listar_ids_cte_filtrados(filtro, request.app.state.caminho_banco)
    return {"ids": ids, "total": len(ids)}


@router.get("/notas/{nota_id}", dependencies=[Depends(exigir_permissao("nfe", "notas"))])
def detalhar_cte(nota_id: int, request: Request) -> dict:
    det = obter_cte_detalhada(nota_id, request.app.state.caminho_banco)
    if not det:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CT-e não encontrado.")
    return det


@router.get("/pdf/dacte/{nota_id}", dependencies=[Depends(exigir_permissao("pdf", "nfe"))])
def baixar_dacte_individual(nota_id: int, request: Request) -> Response:
    det = obter_cte_detalhada(nota_id, request.app.state.caminho_banco)
    if not det:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CT-e não encontrado.")
    nota = det["nota"]
    try:
        pdf_bytes = gerar_dacte_pdf_bytes(
            det["xml_original"],
            situacao=nota.get("situacao", "AUTORIZADA"),
            eventos=det.get("eventos") or [],
        )
    except ErroParserCTe as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    ident = (nota.get("numero") or nota.get("chave_acesso") or str(nota_id)).strip()
    ident_seguro = "".join(ch for ch in ident if ch.isalnum() or ch in ("-", "_")) or str(nota_id)
    nome = f"DACTE_CTe_{ident_seguro}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


class LoteCTePdfPayload(BaseModel):
    nota_ids: list[int] = Field(..., min_length=1)
    ordenar_por: str = "data"
    incluir_canceladas: bool = False
    incluir_capa: bool = True
    periodo: str = ""


class ExportacaoCTePayload(BaseModel):
    nota_ids: list[int] = Field(..., min_length=1)
    periodo: str = ""
    incluir_eventos: bool = True


def _obter_cnpj_nome_arquivo_cte(caminho_banco: Path) -> str:
    configs = obter_todas_configuracoes(caminho_banco)
    cnpj_nome = configs.get("cert_cnpj", "")
    if not cnpj_nome:
        empresas = listar_empresas(caminho_banco)
        if empresas:
            cnpj_nome = empresas[0]["cnpj"]
    return cnpj_nome


@router.post("/pdf/lote", dependencies=[Depends(exigir_permissao("pdf", "nfe"))])
def iniciar_pdf_lote_cte(payload: LoteCTePdfPayload, request: Request) -> dict:
    if payload.ordenar_por not in ("data", "emitente", "prestador", "numero"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ordenação inválida. Use 'data', 'emitente' ou 'numero'.",
        )
    caminho_banco: Path = request.app.state.caminho_banco
    gerenciador: GerenciadorPdfLoteCTe = request.app.state.gerenciador_pdf_lote_cte
    opcoes = OpcoesLoteCTe(
        nota_ids=payload.nota_ids,
        ordenar_por=payload.ordenar_por,
        incluir_canceladas=payload.incluir_canceladas,
        incluir_capa=payload.incluir_capa,
        cnpj_nome_arquivo=_obter_cnpj_nome_arquivo_cte(caminho_banco),
        periodo_nome_arquivo=payload.periodo,
    )
    job = gerenciador.iniciar_job(opcoes, caminho_banco)
    return job.para_dict_publico()


@router.get("/pdf/lote/{job_id}/status", dependencies=[Depends(exigir_permissao("pdf", "nfe"))])
def status_pdf_lote_cte(job_id: str, request: Request) -> dict:
    gerenciador: GerenciadorPdfLoteCTe = request.app.state.gerenciador_pdf_lote_cte
    job = gerenciador.obter_job(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote de DACTEs não encontrado.")
    return job.para_dict_publico()


@router.get("/pdf/lote/{job_id}/baixar", dependencies=[Depends(exigir_permissao("pdf", "nfe"))])
def baixar_pdf_lote_cte(job_id: str, request: Request) -> Response:
    gerenciador: GerenciadorPdfLoteCTe = request.app.state.gerenciador_pdf_lote_cte
    job = gerenciador.obter_job(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote de DACTEs não encontrado.")
    if job.status != "CONCLUIDO" or not job.caminho_arquivo:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="O lote de DACTEs ainda não foi concluído.")
    caminho = Path(job.caminho_arquivo)
    if not caminho.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo do lote não encontrado.")
    return Response(
        content=caminho.read_bytes(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{job.nome_arquivo}"'},
    )


@router.post("/exportacao/excel", dependencies=[Depends(exigir_permissao("exportacao", "nfe"))])
def exportar_excel_cte(payload: ExportacaoCTePayload, request: Request) -> Response:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        conteudo = gerar_excel_cte_bytes(payload.nota_ids, caminho_banco)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    nome = sugerir_nome_excel_cte(_obter_cnpj_nome_arquivo_cte(caminho_banco), payload.periodo)
    return Response(
        content=conteudo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@router.post("/exportacao/zip", dependencies=[Depends(exigir_permissao("exportacao", "nfe"))])
def exportar_zip_cte(payload: ExportacaoCTePayload, request: Request) -> Response:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        conteudo, _ = gerar_zip_xmls_cte_bytes(payload.nota_ids, payload.incluir_eventos, caminho_banco)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    nome = sugerir_nome_zip_cte(_obter_cnpj_nome_arquivo_cte(caminho_banco), payload.periodo)
    return Response(
        content=conteudo,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@router.get("/painel/resumo", dependencies=[Depends(exigir_permissao("painel", "nfe"))])
def resumo_painel_cte(
    request: Request,
    ambiente: str | None = Query(default=None),
    ano: int | None = Query(default=None),
) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    amb = _resolver_ambiente_cte(request, ambiente)
    ano_ref = ano or datetime.now().year
    resumo_anual = obter_resumo_anual_cte(ambiente=amb, ano=ano_ref, caminho_banco=caminho_banco)
    contadores = obter_contadores_cte(amb, caminho_banco)
    cursores = listar_cursores_cte(amb, caminho_banco)
    alerta_60 = any(c.get("alerta_retencao_60_dias") for c in cursores)
    return {
        "ambiente": amb,
        "ano": ano_ref,
        "contadores": contadores,
        "total_anual": resumo_anual.get("total_anual", {}),
        "meses": resumo_anual.get("meses", []),
        "alerta_retencao_60_dias": alerta_60,
    }
