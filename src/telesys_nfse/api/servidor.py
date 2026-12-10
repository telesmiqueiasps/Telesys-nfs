"""Fábrica da aplicação FastAPI local (exclusivamente 127.0.0.1)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from telesys_nfse import __version__
from telesys_nfse.adn.sincronizador import GerenciadorSincronizacao
from telesys_nfse.api.rotas_admin import router as router_admin
from telesys_nfse.api.rotas_auth import router as router_auth
from telesys_nfse.api.rotas_config import router as router_config
from telesys_nfse.api.rotas_cte import router as router_cte
from telesys_nfse.api.rotas_exportacao import router as router_exportacao
from telesys_nfse.api.rotas_nfe import router as router_nfe
from telesys_nfse.api.rotas_notas import router as router_notas
from telesys_nfse.api.rotas_pdf import router as router_pdf
from telesys_nfse.api.rotas_sync import router as router_sync
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.certificado.cofre import CofreSenhas
from telesys_nfse.cte.sincronizador_cte import GerenciadorSyncCTe
from telesys_nfse.nfe.sincronizador_nfe import GerenciadorSyncNFe
from telesys_nfse.pdf.lote import GerenciadorPdfLote
from telesys_nfse.pdf.lote_cte import GerenciadorPdfLoteCTe
from telesys_nfse.pdf.lote_nfe import GerenciadorPdfLoteNFe
from telesys_nfse.config import (
    gerar_token_sessao,
    obter_caminho_banco,
    obter_diretorio_backups,
    obter_diretorio_certificados,
    obter_diretorio_icons,
    obter_diretorio_web,
)


def criar_app(
    *,
    token_sessao: str | None = None,
    caminho_banco: Path | None = None,
    diretorio_backups: Path | None = None,
    diretorio_certificados: Path | None = None,
    cofre_senhas: CofreSenhas | None = None,
    exigir_login_usuario: bool = True,
    http_client_validador=None,
) -> FastAPI:
    """Cria e configura a instância FastAPI com banco migrado e token de sessão."""
    banco = caminho_banco or obter_caminho_banco()
    executar_migracoes(banco)

    app = FastAPI(
        title="Telesys Notas - API Local",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    app.state.token_sessao = token_sessao or gerar_token_sessao()
    app.state.caminho_banco = banco
    app.state.diretorio_backups = diretorio_backups or obter_diretorio_backups()
    app.state.diretorio_certificados = diretorio_certificados or obter_diretorio_certificados()
    app.state.cofre_senhas = cofre_senhas or CofreSenhas()
    app.state.gerenciador_sync = GerenciadorSincronizacao()
    app.state.gerenciador_sync_nfe = GerenciadorSyncNFe()
    app.state.gerenciador_sync_cte = GerenciadorSyncCTe()
    app.state.gerenciador_pdf_lote = GerenciadorPdfLote()
    app.state.gerenciador_pdf_lote_nfe = GerenciadorPdfLoteNFe()
    app.state.gerenciador_pdf_lote_cte = GerenciadorPdfLoteCTe()
    app.state.exigir_login_usuario = exigir_login_usuario
    app.state.sessoes_usuario = {}
    app.state.http_client_validador = http_client_validador

    app.include_router(router_auth)
    app.include_router(router_admin)
    app.include_router(router_config)
    app.include_router(router_sync)
    app.include_router(router_notas)
    app.include_router(router_nfe)
    app.include_router(router_cte)
    app.include_router(router_pdf)
    app.include_router(router_exportacao)

    dir_icons = obter_diretorio_icons()
    if dir_icons.exists():
        app.mount("/icons", StaticFiles(directory=str(dir_icons)), name="icons")

    dir_web = obter_diretorio_web()
    if dir_web.exists():
        app.mount("/static", StaticFiles(directory=str(dir_web)), name="static")

        @app.get("/", include_in_schema=False)
        def pagina_inicial() -> FileResponse:
            return FileResponse(str(dir_web / "index.html"))

    return app
