"""Rotas da API para exportação em Excel (.xlsx) e pacote ZIP de XMLs originais."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from telesys_nfse.api.dependencias import exigir_permissao, verificar_token_sessao
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.empresa_repo import listar_empresas
from telesys_nfse.exportacao.excel import gerar_excel_notas_bytes, sugerir_nome_excel
from telesys_nfse.exportacao.zip_xml import gerar_zip_xmls_bytes, sugerir_nome_zip_xml

router = APIRouter(
    prefix="/api/exportacao",
    tags=["exportacao"],
    dependencies=[Depends(verificar_token_sessao), Depends(exigir_permissao("exportacao"))],
)


class ExportacaoPayload(BaseModel):
    nota_ids: list[int] = Field(..., min_length=1)
    periodo: str = ""


def _obter_cnpj_nome(caminho_banco: Path) -> str:
    configs = obter_todas_configuracoes(caminho_banco)
    cnpj = configs.get("cert_cnpj", "")
    if not cnpj:
        empresas = listar_empresas(caminho_banco)
        if empresas:
            cnpj = empresas[0]["cnpj"]
    return cnpj


@router.post("/excel")
def exportar_excel(payload: ExportacaoPayload, request: Request) -> Response:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        conteudo = gerar_excel_notas_bytes(payload.nota_ids, caminho_banco)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    nome = sugerir_nome_excel(_obter_cnpj_nome(caminho_banco), payload.periodo)
    return Response(
        content=conteudo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@router.post("/xml-zip")
def exportar_xml_zip(payload: ExportacaoPayload, request: Request) -> Response:
    caminho_banco: Path = request.app.state.caminho_banco
    try:
        conteudo = gerar_zip_xmls_bytes(payload.nota_ids, caminho_banco)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    nome = sugerir_nome_zip_xml(_obter_cnpj_nome(caminho_banco), payload.periodo)
    return Response(
        content=conteudo,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )
