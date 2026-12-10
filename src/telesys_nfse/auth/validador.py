"""Validação online de licença/acesso via ID validador em https://mtsistemvalidador.netlify.app/clientes.json."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import httpx

URL_VALIDADOR_CLIENTES = "https://mtsistemvalidador.netlify.app/clientes.json"


@dataclass
class ResultadoValidacao:
    autorizado: bool
    status: str  # ok | bloqueado | nao_encontrado | nao_configurado | erro_conexao
    mensagem: str
    id_validador: str = ""
    versao_atual: str = ""
    exe_url: str = ""
    mensagem_update: str = ""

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
