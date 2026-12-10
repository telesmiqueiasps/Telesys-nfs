"""Rotas da API para geração de DANFSe individual (Fase 4) e em lote (Fase 5)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import exigir_permissao, verificar_token_sessao
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.empresa_repo import listar_empresas
from telesys_nfse.banco.repositorios.nota_repo import obter_nota_detalhada
from telesys_nfse.pdf.danfse import gerar_danfse_pdf_bytes
from telesys_nfse.pdf.lote import GerenciadorPdfLote, OpcoesLotePDF
from telesys_nfse.xml.parser_nfse import ErroParserXML

router = APIRouter(
    prefix="/api/pdf",
    tags=["pdf"],
    dependencies=[Depends(verificar_token_sessao), Depends(exigir_permissao("pdf"))],
)


@router.get("/danfse/{nota_id}")
def baixar_danfse_individual(
    nota_id: int,
    request: Request,
    inline: bool = Query(default=False),
) -> Response:
    detalhes = obter_nota_detalhada(nota_id, request.app.state.caminho_banco)
    if not detalhes:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nota fiscal não encontrada.")

    xml_original = detalhes.get("xml_original") or ""
    if not xml_original:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="XML original desta nota não está disponível no banco de dados.",
        )

    nota = detalhes["nota"]
    try:
        pdf_bytes = gerar_danfse_pdf_bytes(
            xml_original,
            situacao=nota.get("situacao", "ATIVA"),
            eventos=detalhes.get("eventos", []),
        )
    except ErroParserXML as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    numero = nota.get("numero") or str(nota_id)
    chave = nota.get("chave_acesso") or str(nota_id)
    disposicao = "inline" if inline else "attachment"
    nome_arquivo = f"DANFSe_{numero}_{chave[:14]}.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposicao}; filename="{nome_arquivo}"'},
    )


class LotePdfPayload(BaseModel):
    nota_ids: list[int] = Field(..., min_length=1)
    ordenar_por: str = "data"
    incluir_canceladas: bool = False
    incluir_substituidas: bool = False
    incluir_capa: bool = True
    periodo: str = ""


@router.post("/lote")
def iniciar_pdf_lote(payload: LotePdfPayload, request: Request) -> dict:
    if payload.ordenar_por not in ("data", "prestador", "numero"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ordenação inválida. Use 'data', 'prestador' ou 'numero'.",
        )

    caminho_banco: Path = request.app.state.caminho_banco
    configs = obter_todas_configuracoes(caminho_banco)
    cnpj_nome = configs.get("cert_cnpj", "")
    if not cnpj_nome:
        empresas = listar_empresas(caminho_banco)
        if empresas:
            cnpj_nome = empresas[0]["cnpj"]

    gerenciador: GerenciadorPdfLote = request.app.state.gerenciador_pdf_lote
    opcoes = OpcoesLotePDF(
        nota_ids=payload.nota_ids,
        ordenar_por=payload.ordenar_por,
        incluir_canceladas=payload.incluir_canceladas,
        incluir_substituidas=payload.incluir_substituidas,
        incluir_capa=payload.incluir_capa,
        cnpj_nome_arquivo=cnpj_nome,
        periodo_nome_arquivo=payload.periodo,
    )
    job = gerenciador.iniciar_job(opcoes, caminho_banco)
    return job.para_dict_publico()


@router.get("/lote/{job_id}/status")
def consultar_status_lote(job_id: str, request: Request) -> dict:
    gerenciador: GerenciadorPdfLote = request.app.state.gerenciador_pdf_lote
    job = gerenciador.obter_job(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote de PDF não encontrado.")
    return job.para_dict_publico()


@router.get("/lote/{job_id}/baixar")
def baixar_pdf_lote(job_id: str, request: Request) -> Response:
    gerenciador: GerenciadorPdfLote = request.app.state.gerenciador_pdf_lote
    job = gerenciador.obter_job(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote de PDF não encontrado.")
    if job.status != "CONCLUIDO" or not job.caminho_arquivo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O PDF em lote ainda não está pronto para download.",
        )

    arquivo = Path(job.caminho_arquivo)
    if not arquivo.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo temporário do lote não encontrado.")

    return Response(
        content=arquivo.read_bytes(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{job.nome_arquivo}"'},
    )
