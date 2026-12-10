"""Rotas da tela de Configurações: certificado A1, matriz/filiais, ambiente, tema e backup."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field

from telesys_nfse import __autor__, __version__
from telesys_nfse.api.dependencias import (
    exigir_permissao,
    obter_usuario_atual,
    verificar_token_sessao,
)
from telesys_nfse.banco.backup import criar_backup_banco, listar_backups
from telesys_nfse.banco.repositorios.config_repo import (
    obter_todas_configuracoes,
    salvar_varias_configuracoes,
)
from telesys_nfse.banco.repositorios.empresa_repo import (
    cadastrar_ou_atualizar_empresa,
    listar_empresas,
    remover_empresa,
)
from telesys_nfse.certificado.cofre import CofreSenhas
from telesys_nfse.certificado.gerenciador import (
    ErroCertificado,
    carregar_e_validar_pfx,
    testar_conexao_adn,
)
from telesys_nfse.config import (
    AMBIENTES_CTE_VALIDOS,
    AMBIENTES_NFE_VALIDOS,
    AMBIENTES_VALIDOS,
    DIAS_ALERTA_CERTIFICADO,
    UFS_IBGE,
    obter_caminho_banco,
    obter_diretorio_backups,
    obter_diretorio_certificados,
)

router = APIRouter(
    prefix="/api",
    tags=["configuracoes"],
    dependencies=[Depends(verificar_token_sessao)],
)


class PreferenciasPayload(BaseModel):
    ambiente: str | None = None
    ambiente_nfe: str | None = None
    ambiente_cte: str | None = None
    uf_autor: str | None = None
    pasta_xml_nfe: str | None = None
    pasta_xml_cte: str | None = None
    tema: str | None = None


class EmpresaCriarPayload(BaseModel):
    cnpj: str = Field(..., min_length=14)
    razao_social: str = ""
    tipo: str = "FILIAL"
    ativo: bool = True


class TesteConexaoPayload(BaseModel):
    ambiente: str | None = None
    cnpj_consulta: str | None = None


def _obter_cofre(request: Request) -> CofreSenhas:
    return request.app.state.cofre_senhas


def _obter_caminho_banco(request: Request) -> Path:
    return request.app.state.caminho_banco


def _montar_status_certificado(configs: dict[str, str], cofre: CofreSenhas) -> dict | None:
    caminho_str = configs.get("cert_caminho", "")
    if not caminho_str:
        return None

    caminho = Path(caminho_str)
    valido_ate_str = configs.get("cert_valido_ate", "")
    dias_para_vencer = 0
    vencido = False
    alerta_vencimento = False

    if valido_ate_str:
        try:
            valido_ate = datetime.fromisoformat(valido_ate_str)
            agora = datetime.now(timezone.utc)
            dias_para_vencer = (valido_ate - agora).days
            vencido = agora > valido_ate
            alerta_vencimento = vencido or (dias_para_vencer <= DIAS_ALERTA_CERTIFICADO)
        except ValueError:
            pass

    return {
        "configurado": True,
        "arquivo_existe": caminho.exists(),
        "possui_senha_cofre": bool(cofre.obter_senha()),
        "titular": configs.get("cert_titular", ""),
        "cnpj": configs.get("cert_cnpj") or None,
        "cnpj_formatado": configs.get("cert_cnpj_formatado") or None,
        "raiz_cnpj": configs.get("cert_raiz_cnpj") or None,
        "emissor": configs.get("cert_emissor", ""),
        "numero_serie": configs.get("cert_serial", ""),
        "valido_de": configs.get("cert_valido_de", ""),
        "valido_ate": valido_ate_str,
        "dias_para_vencer": dias_para_vencer,
        "vencido": vencido,
        "alerta_vencimento": alerta_vencimento,
    }


@router.get("/saude", dependencies=[Depends(obter_usuario_atual)])
def verificar_saude(request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    configs = obter_todas_configuracoes(caminho_banco)
    return {
        "status": "ok",
        "versao": __version__,
        "desenvolvedor": __autor__,
        "ambiente": configs.get("ambiente_padrao", "producao_restrita"),
        "caminho_banco": str(caminho_banco),
    }


@router.get("/configuracoes", dependencies=[Depends(exigir_permissao("configuracoes", "painel"))])
def obter_configuracoes_completas(request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    cofre = _obter_cofre(request)
    configs = obter_todas_configuracoes(caminho_banco)
    dir_backups = request.app.state.diretorio_backups

    return {
        "ambiente": configs.get("ambiente_padrao", "producao_restrita"),
        "ambiente_nfe": configs.get("ambiente_nfe", "homologacao"),
        "ambiente_cte": configs.get("ambiente_cte", "homologacao"),
        "uf_autor": configs.get("uf_autor", "25"),
        "pasta_xml_nfe": configs.get("pasta_xml_nfe", ""),
        "pasta_xml_cte": configs.get("pasta_xml_cte", ""),
        "ufs_ibge": UFS_IBGE,
        "tema": configs.get("tema", "claro"),
        "certificado": _montar_status_certificado(configs, cofre),
        "empresas": listar_empresas(caminho_banco),
        "caminho_banco": str(caminho_banco),
        "backups": listar_backups(dir_backups),
    }


@router.post("/configuracoes/preferencias")
def atualizar_preferencias(
    payload: PreferenciasPayload,
    request: Request,
    usuario: dict = Depends(obter_usuario_atual),
) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    alteracoes: dict[str, str] = {}

    if payload.ambiente is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar o ambiente do ADN.",
            )
        if payload.ambiente not in AMBIENTES_VALIDOS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ambiente inválido. Escolha 'producao_restrita' ou 'producao'.",
            )
        alteracoes["ambiente_padrao"] = payload.ambiente

    if payload.ambiente_nfe is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar o ambiente da NF-e.",
            )
        if payload.ambiente_nfe not in AMBIENTES_NFE_VALIDOS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ambiente NF-e inválido. Escolha 'homologacao' ou 'producao'.",
            )
        alteracoes["ambiente_nfe"] = payload.ambiente_nfe

    if payload.ambiente_cte is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar o ambiente do CT-e.",
            )
        if payload.ambiente_cte not in AMBIENTES_CTE_VALIDOS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ambiente CT-e inválido. Escolha 'homologacao' ou 'producao'.",
            )
        alteracoes["ambiente_cte"] = payload.ambiente_cte

    if payload.pasta_xml_cte is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar a pasta de XMLs do CT-e.",
            )
        alteracoes["pasta_xml_cte"] = payload.pasta_xml_cte.strip()

    if payload.uf_autor is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar a UF do autor.",
            )
        uf_cod = payload.uf_autor.strip()
        if uf_cod and uf_cod not in UFS_IBGE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Código de UF IBGE inválido.",
            )
        alteracoes["uf_autor"] = uf_cod

    if payload.pasta_xml_nfe is not None:
        if not usuario.get("is_admin") and not (usuario.get("permissoes") or {}).get("configuracoes"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seu usuário não tem permissão para alterar a pasta de XMLs NF-e.",
            )
        alteracoes["pasta_xml_nfe"] = payload.pasta_xml_nfe.strip()

    if payload.tema is not None:
        if payload.tema not in ("claro", "escuro"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tema inválido. Escolha 'claro' ou 'escuro'.",
            )
        alteracoes["tema"] = payload.tema

    if alteracoes:
        salvar_varias_configuracoes(alteracoes, caminho_banco)

    return {"mensagem": "Preferências salvas com sucesso.", "alteracoes": alteracoes}


@router.post("/configuracoes/certificado", dependencies=[Depends(exigir_permissao("configuracoes"))])
async def carregar_certificado(
    request: Request,
    arquivo: UploadFile = File(...),
    senha: str = Form(...),
) -> dict:
    nome = (arquivo.filename or "").lower()
    if not (nome.endswith(".pfx") or nome.endswith(".p12")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Envie um arquivo de certificado A1 no formato .pfx ou .p12.",
        )

    conteudo = await arquivo.read()
    try:
        info = carregar_e_validar_pfx(conteudo, senha)
    except ErroCertificado as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    dir_certs: Path = request.app.state.diretorio_certificados
    dir_certs.mkdir(parents=True, exist_ok=True)
    destino_pfx = dir_certs / "certificado_a1.pfx"
    destino_pfx.write_bytes(conteudo)

    cofre = _obter_cofre(request)
    cofre.salvar_senha(senha)

    caminho_banco = _obter_caminho_banco(request)
    salvar_varias_configuracoes(
        {
            "cert_caminho": str(destino_pfx),
            "cert_titular": info.titular,
            "cert_cnpj": info.cnpj or "",
            "cert_cnpj_formatado": info.cnpj_formatado or "",
            "cert_raiz_cnpj": info.raiz_cnpj or "",
            "cert_emissor": info.emissor,
            "cert_serial": info.numero_serie,
            "cert_valido_de": info.valido_de,
            "cert_valido_ate": info.valido_ate,
        },
        caminho_banco,
    )

    if info.cnpj:
        cadastrar_ou_atualizar_empresa(
            cnpj=info.cnpj,
            razao_social=info.titular,
            tipo="MATRIZ",
            ativo=True,
            caminho_banco=caminho_banco,
        )

    return {
        "mensagem": "Certificado A1 validado e salvo com segurança.",
        "certificado": info.para_dict(),
        "empresas": listar_empresas(caminho_banco),
    }


@router.delete("/configuracoes/certificado", dependencies=[Depends(exigir_permissao("configuracoes"))])
def remover_certificado(request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    cofre = _obter_cofre(request)
    configs = obter_todas_configuracoes(caminho_banco)

    caminho_str = configs.get("cert_caminho", "")
    if caminho_str:
        Path(caminho_str).unlink(missing_ok=True)

    cofre.remover_senha()
    salvar_varias_configuracoes(
        {
            "cert_caminho": "",
            "cert_titular": "",
            "cert_cnpj": "",
            "cert_cnpj_formatado": "",
            "cert_raiz_cnpj": "",
            "cert_emissor": "",
            "cert_serial": "",
            "cert_valido_de": "",
            "cert_valido_ate": "",
        },
        caminho_banco,
    )
    return {"mensagem": "Certificado digital removido com sucesso."}


@router.post("/configuracoes/certificado/testar", dependencies=[Depends(exigir_permissao("configuracoes"))])
def testar_certificado_adn(payload: TesteConexaoPayload, request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    cofre = _obter_cofre(request)
    configs = obter_todas_configuracoes(caminho_banco)

    caminho_str = configs.get("cert_caminho", "")
    if not caminho_str or not Path(caminho_str).exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhum certificado A1 configurado. Carregue o arquivo .pfx primeiro.",
        )

    senha = cofre.obter_senha()
    if not senha:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A senha do certificado não foi encontrada no Cofre do Windows. Recarregue o certificado.",
        )

    ambiente = payload.ambiente or configs.get("ambiente_padrao", "producao_restrita")
    if ambiente not in AMBIENTES_VALIDOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ambiente inválido.")

    return testar_conexao_adn(
        caminho_pfx=Path(caminho_str),
        senha=senha,
        ambiente=ambiente,
        cnpj_consulta=payload.cnpj_consulta,
    )


@router.post("/configuracoes/empresas", dependencies=[Depends(exigir_permissao("configuracoes"))])
def adicionar_empresa(payload: EmpresaCriarPayload, request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    configs = obter_todas_configuracoes(caminho_banco)
    raiz_cert = configs.get("cert_raiz_cnpj") or None

    try:
        empresa = cadastrar_ou_atualizar_empresa(
            cnpj=payload.cnpj,
            razao_social=payload.razao_social,
            tipo=payload.tipo,
            ativo=payload.ativo,
            raiz_esperada=raiz_cert,
            caminho_banco=caminho_banco,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return {
        "mensagem": "Empresa cadastrada com sucesso.",
        "empresa": empresa,
        "empresas": listar_empresas(caminho_banco),
    }


@router.delete("/configuracoes/empresas/{empresa_id}", dependencies=[Depends(exigir_permissao("configuracoes"))])
def excluir_empresa(empresa_id: int, request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    removido = remover_empresa(empresa_id, caminho_banco)
    if not removido:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Empresa não encontrada.")
    return {
        "mensagem": "Empresa removida com sucesso.",
        "empresas": listar_empresas(caminho_banco),
    }


@router.post("/configuracoes/backup", dependencies=[Depends(exigir_permissao("configuracoes"))])
def gerar_backup(request: Request) -> dict:
    caminho_banco = _obter_caminho_banco(request)
    dir_backups = request.app.state.diretorio_backups
    try:
        backup = criar_backup_banco(caminho_banco, dir_backups)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return {
        "mensagem": f"Backup criado com sucesso: {backup['arquivo']}",
        "backup": backup,
        "backups": listar_backups(dir_backups),
    }
