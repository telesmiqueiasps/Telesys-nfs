"""Rotas da API para sincronização incremental por NSU com o ADN."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from telesys_nfse.adn.sincronizador import GerenciadorSincronizacao
from telesys_nfse.api.dependencias import exigir_permissao, verificar_token_sessao
from telesys_nfse.banco.repositorios.config_repo import obter_todas_configuracoes
from telesys_nfse.banco.repositorios.empresa_repo import (
    formatar_cnpj,
    listar_empresas,
    normalizar_cnpj,
)
from telesys_nfse.banco.repositorios.sync_repo import (
    listar_cursores_nsu,
    listar_historico_sincronizacao,
    obter_contadores_banco,
)
from telesys_nfse.certificado.cofre import CofreSenhas
from telesys_nfse.config import AMBIENTES_VALIDOS

router = APIRouter(
    prefix="/api/sincronizacao",
    tags=["sincronizacao"],
    dependencies=[Depends(verificar_token_sessao)],
)


class IniciarSyncPayload(BaseModel):
    ambiente: str | None = None
    cnpj_consulta: str | None = None


@router.get("/status", dependencies=[Depends(exigir_permissao("sincronizacao", "painel"))])
def obter_status_sincronizacao(
    request: Request,
    ambiente: str | None = Query(default=None),
) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    gerenciador: GerenciadorSincronizacao = request.app.state.gerenciador_sync
    configs = obter_todas_configuracoes(caminho_banco)

    amb = ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if amb not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")

    empresas = listar_empresas(caminho_banco)
    cursores = {c["cnpj_consulta"]: c for c in listar_cursores_nsu(amb, caminho_banco)}

    cursores_empresas = []
    for emp in empresas:
        cur = cursores.get(emp["cnpj"])
        cursores_empresas.append(
            {
                "cnpj": emp["cnpj"],
                "cnpj_formatado": emp["cnpj_formatado"],
                "razao_social": emp["razao_social"],
                "tipo": emp["tipo"],
                "ativo": emp["ativo"],
                "ultimo_nsu": cur["ultimo_nsu"] if cur else 0,
                "ultima_sincronizacao": cur["ultima_sincronizacao"] if cur else None,
            }
        )

    historico = listar_historico_sincronizacao(30, caminho_banco)
    for item in historico:
        item["cnpj_formatado"] = formatar_cnpj(item["cnpj_consulta"])

    return {
        "ambiente": amb,
        "estado": gerenciador.obter_estado(),
        "empresas": cursores_empresas,
        "contadores": obter_contadores_banco(amb, caminho_banco),
        "historico": historico,
    }


@router.post("/iniciar", dependencies=[Depends(exigir_permissao("sincronizacao"))])
def iniciar_sincronizacao(payload: IniciarSyncPayload, request: Request) -> dict:
    caminho_banco: Path = request.app.state.caminho_banco
    cofre: CofreSenhas = request.app.state.cofre_senhas
    gerenciador: GerenciadorSincronizacao = request.app.state.gerenciador_sync
    configs = obter_todas_configuracoes(caminho_banco)

    ambiente = payload.ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if ambiente not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")

    caminho_pfx_str = configs.get("cert_caminho", "")
    if not caminho_pfx_str or not Path(caminho_pfx_str).exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhum certificado A1 configurado. Configure o certificado antes de sincronizar.",
        )

    senha = cofre.obter_senha()
    if not senha:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Senha do certificado não encontrada no Cofre do Windows. Recarregue o certificado.",
        )

    if payload.cnpj_consulta and payload.cnpj_consulta.upper() != "TODOS":
        cnpjs = [normalizar_cnpj(payload.cnpj_consulta)]
    else:
        empresas_ativas = [e["cnpj"] for e in listar_empresas(caminho_banco) if e["ativo"]]
        if empresas_ativas:
            cnpjs = empresas_ativas
        elif configs.get("cert_cnpj"):
            cnpjs = [configs["cert_cnpj"]]
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Nenhum CNPJ cadastrado. Cadastre a matriz ou filial em Configurações.",
            )

    try:
        estado = gerenciador.iniciar(
            ambiente=ambiente,
            cnpjs=cnpjs,
            caminho_pfx=Path(caminho_pfx_str),
            senha=senha,
            caminho_banco=caminho_banco,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return {"mensagem": "Sincronização iniciada.", "estado": estado}


@router.post("/interromper", dependencies=[Depends(exigir_permissao("sincronizacao"))])
def interromper_sincronizacao(request: Request) -> dict:
    gerenciador: GerenciadorSincronizacao = request.app.state.gerenciador_sync
    return gerenciador.solicitar_interrupcao()
