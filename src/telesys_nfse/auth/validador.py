"""Validação online de licença/acesso via ID validador em https://mtsistemvalidador.netlify.app/clientes.json."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import httpx

from telesys_nfse.seguranca.licenca_ed25519 import (
    ErroLicencaAssinada,
    verificar_token_licenca,
)

URL_VALIDADOR_CLIENTES = "https://mtsistemvalidador.netlify.app/clientes.json"
URL_VALIDADOR_ASSINADO_PADRAO = "https://telesysnfsvalidador.netlify.app/.netlify/functions/validar"
# Chave pública Ed25519 oficial do servidor validador Telesys (somente verificação)
CHAVE_PUBLICA_ED25519_PADRAO = "ydU7H6UpApsxJSMTzhfzKuEg4VUXz88pICUSJFQDWdA="


@dataclass
class ResultadoValidacao:
    autorizado: bool
    status: str  # ok | bloqueado | nao_encontrado | nao_configurado | erro_conexao | assinatura_invalida
    mensagem: str
    id_validador: str = ""
    versao_atual: str = ""
    exe_url: str = ""
    mensagem_update: str = ""
    token_assinado: str = ""
    modo_assinado: bool = False

    def para_dict(self) -> dict:
        return asdict(self)


def validar_id_online(
    id_validador: str,
    *,
    url: str = URL_VALIDADOR_CLIENTES,
    timeout_segundos: float = 8.0,
    http_client: httpx.Client | None = None,
) -> ResultadoValidacao:
    """Consulta o clientes.json online e verifica se o ID está com status 'ok'."""
    id_limpo = (id_validador or "").strip()
    if not id_limpo:
        return ResultadoValidacao(
            autorizado=False,
            status="nao_configurado",
            mensagem="ID validador ainda não configurado nesta instalação. Solicite ao administrador.",
            id_validador="",
        )

    try:
        if http_client is not None:
            resp = http_client.get(url, headers={"Cache-Control": "no-cache"})
        else:
            with httpx.Client(timeout=timeout_segundos, follow_redirects=True) as client:
                resp = client.get(url, headers={"Cache-Control": "no-cache"})
    except httpx.TimeoutException:
        return ResultadoValidacao(
            autorizado=False,
            status="erro_conexao",
            mensagem="Tempo esgotado ao validar o acesso online. Verifique sua conexão com a internet.",
            id_validador=id_limpo,
        )
    except httpx.HTTPError:
        return ResultadoValidacao(
            autorizado=False,
            status="erro_conexao",
            mensagem="Não foi possível conectar ao servidor validador. Verifique sua conexão com a internet.",
            id_validador=id_limpo,
        )

    if resp.status_code != 200:
        return ResultadoValidacao(
            autorizado=False,
            status="erro_conexao",
            mensagem=f"Servidor validador retornou HTTP {resp.status_code}. Tente novamente em instantes.",
            id_validador=id_limpo,
        )

    try:
        dados = resp.json()
    except ValueError:
        return ResultadoValidacao(
            autorizado=False,
            status="erro_conexao",
            mensagem="Resposta inválida recebida do servidor validador.",
            id_validador=id_limpo,
        )

    clientes = dados.get("clientes") if isinstance(dados, dict) else None
    if not isinstance(clientes, list):
        return ResultadoValidacao(
            autorizado=False,
            status="erro_conexao",
            mensagem="Formato inesperado no arquivo clientes.json do validador.",
            id_validador=id_limpo,
        )

    msg_update = str(dados.get("mensagem_update") or "").strip()
    id_upper = id_limpo.upper()

    encontrado = None
    for item in clientes:
        if isinstance(item, dict) and str(item.get("id") or "").strip().upper() == id_upper:
            encontrado = item
            break

    if not encontrado:
        return ResultadoValidacao(
            autorizado=False,
            status="nao_encontrado",
            mensagem="ID validador não encontrado na lista de clientes autorizados.",
            id_validador=id_limpo,
        )

    status_cliente = str(encontrado.get("status") or "").strip().lower()
    versao_atual = str(encontrado.get("versao_atual") or "").strip()
    exe_url = str(encontrado.get("exe_url") or "").strip()

    if status_cliente == "ok":
        return ResultadoValidacao(
            autorizado=True,
            status="ok",
            mensagem="Licença validada com sucesso.",
            id_validador=id_limpo,
            versao_atual=versao_atual,
            exe_url=exe_url,
            mensagem_update=msg_update,
        )

    return ResultadoValidacao(
        autorizado=False,
        status=status_cliente or "bloqueado",
        mensagem="Acesso bloqueado para esta instalação. Entre em contato com o suporte (Miquéias Teles).",
        id_validador=id_limpo,
        versao_atual=versao_atual,
        exe_url=exe_url,
        mensagem_update=msg_update,
    )


def validar_licenca_assinada_ed25519(
    id_validador: str,
    *,
    machine_id: str,
    chave_publica_b64: str,
    url_funcao: str = URL_VALIDADOR_ASSINADO_PADRAO,
    token_cache: str = "",
    timeout_segundos: float = 8.0,
    http_client: httpx.Client | None = None,
) -> ResultadoValidacao:
    """Valida licença via Netlify Function assinada com Ed25519 + trava de Hardware ID (machine_id)."""
    id_limpo = (id_validador or "").strip()
    if not id_limpo:
        return ResultadoValidacao(
            autorizado=False,
            status="nao_configurado",
            mensagem="ID validador ainda não configurado nesta instalação. Solicite ao administrador.",
            id_validador="",
            modo_assinado=True,
        )
    if not (chave_publica_b64 or "").strip():
        return ResultadoValidacao(
            autorizado=False,
            status="assinatura_invalida",
            mensagem="Chave pública Ed25519 não configurada na aba Admin.",
            id_validador=id_limpo,
            modo_assinado=True,
        )

    payload_req = {"id": id_limpo, "machine_id": machine_id}
    erro_rede = False
    resp = None
    try:
        if http_client is not None:
            resp = http_client.post(url_funcao, json=payload_req, headers={"Cache-Control": "no-cache"})
        else:
            with httpx.Client(timeout=timeout_segundos, follow_redirects=True) as client:
                resp = client.post(url_funcao, json=payload_req, headers={"Cache-Control": "no-cache"})
    except (httpx.TimeoutException, httpx.HTTPError):
        erro_rede = True

    if not erro_rede and resp is not None:
        if resp.status_code != 200:
            try:
                det = resp.json().get("mensagem") or resp.json().get("error") or ""
            except Exception:
                det = ""
            return ResultadoValidacao(
                autorizado=False,
                status="bloqueado" if resp.status_code == 403 else "erro_conexao",
                mensagem=det or f"Servidor validador retornou HTTP {resp.status_code}.",
                id_validador=id_limpo,
                modo_assinado=True,
            )
        try:
            dados = resp.json()
            token = str(dados.get("token") or "").strip()
            verificado = verificar_token_licenca(
                token,
                chave_publica_b64,
                id_esperado=id_limpo,
                machine_id_esperado=machine_id,
            )
            return ResultadoValidacao(
                autorizado=True,
                status="ok",
                mensagem="Licença assinada (Ed25519) validada para esta máquina.",
                id_validador=id_limpo,
                versao_atual=str(verificado.get("versao_atual") or ""),
                exe_url=str(verificado.get("exe_url") or ""),
                mensagem_update=str(verificado.get("mensagem_update") or ""),
                token_assinado=token,
                modo_assinado=True,
            )
        except ErroLicencaAssinada as exc:
            return ResultadoValidacao(
                autorizado=False,
                status="assinatura_invalida",
                mensagem=str(exc),
                id_validador=id_limpo,
                modo_assinado=True,
            )
        except Exception:
            return ResultadoValidacao(
                autorizado=False,
                status="assinatura_invalida",
                mensagem="Resposta inválida do servidor validador assinado.",
                id_validador=id_limpo,
                modo_assinado=True,
            )

    # Sem internet: só libera se houver token Ed25519 em cache ainda válido e para ESTA máquina
    if token_cache:
        try:
            verificado = verificar_token_licenca(
                token_cache,
                chave_publica_b64,
                id_esperado=id_limpo,
                machine_id_esperado=machine_id,
            )
            return ResultadoValidacao(
                autorizado=True,
                status="ok",
                mensagem="Acesso offline liberado via token assinado Ed25519 (dentro do prazo de validade).",
                id_validador=id_limpo,
                versao_atual=str(verificado.get("versao_atual") or ""),
                token_assinado=token_cache,
                modo_assinado=True,
            )
        except ErroLicencaAssinada:
            pass

    return ResultadoValidacao(
        autorizado=False,
        status="erro_conexao",
        mensagem="Sem conexão com o servidor validador e sem token assinado válido em cache.",
        id_validador=id_limpo,
        modo_assinado=True,
    )
