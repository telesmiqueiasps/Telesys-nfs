"""Testes automatizados de autenticação multiusuário, permissões, aba Admin e ID validador online."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import SENHA_ADMIN_PADRAO, executar_migracoes


def _criar_http_mock_validador(clientes: list[dict]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "mensagem_update": "Atualização disponível",
                "clientes": clientes,
            },
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_admin_padrao_hash_seguro_e_acesso_sem_validador(tmp_path: Path) -> None:
    banco = tmp_path / "auth.db"
    executar_migracoes(banco)

    # Garante que a senha padrão do admin nunca está em texto puro no banco
    assert SENHA_ADMIN_PADRAO.encode("utf-8") not in banco.read_bytes()

    token = "token-janela-123"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=True,
        http_client_validador=_criar_http_mock_validador([]),
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    # Sem login de usuário -> 401 nas rotas protegidas
    assert client.get("/api/notas", headers=headers).status_code == 401
    assert client.get("/api/admin/dados", headers=headers).status_code == 401

    # Cards públicos de login já trazem o admin
    r_cards = client.get("/api/auth/usuarios", headers=headers)
    assert r_cards.status_code == 200
    assert any(u["usuario"] == "admin" for u in r_cards.json()["usuarios"])

    # Login do admin entra direto mesmo sem id_validador configurado
    r_login = client.post(
        "/api/auth/login",
        headers=headers,
        json={"usuario": "admin", "senha": SENHA_ADMIN_PADRAO},
    )
    assert r_login.status_code == 200
    tok_admin = r_login.json()["token_usuario"]
    assert r_login.json()["usuario"]["is_admin"] is True

    h_admin = {**headers, "X-Usuario-Token": tok_admin}
    assert client.get("/api/admin/dados", headers=h_admin).status_code == 200


def test_multiusuario_validador_online_ok_bloqueado_e_permissoes(tmp_path: Path) -> None:
    banco = tmp_path / "auth_val.db"
    executar_migracoes(banco)

    estado_remoto = {"status": "bloqueado"}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "clientes": [
                    {"id": "CLIENTETORTAFREIDAMIAOTELESYSNFSE", "status": estado_remoto["status"]},
                ]
            },
        )

    token = "token-janela-val"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=True,
        http_client_validador=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    # 1. Admin faz login e cria usuário operador com permissão apenas em Notas
    tok_admin = client.post(
        "/api/auth/login",
        headers=headers,
        json={"usuario": "admin", "senha": SENHA_ADMIN_PADRAO},
    ).json()["token_usuario"]
    h_admin = {**headers, "X-Usuario-Token": tok_admin}

    r_criar = client.post(
        "/api/admin/usuarios",
        headers=h_admin,
        json={
            "usuario": "operador",
            "nome": "João Operador",
            "senha": "1234",
            "permissoes": {
                "painel": False,
                "notas": True,
                "pdf": False,
                "exportacao": False,
                "sincronizacao": False,
                "configuracoes": False,
            },
        },
    )
    assert r_criar.status_code == 200

    # 2. Operador tenta logar ANTES do admin configurar o ID validador -> bloqueado (403)
    r_sem_id = client.post(
        "/api/auth/login",
        headers=headers,
        json={"usuario": "operador", "senha": "1234"},
    )
    assert r_sem_id.status_code == 403
    assert "não configurado" in r_sem_id.json()["detail"]

    # 3. Admin configura ID validador, mas status remoto é "bloqueado" -> operador bloqueado (403)
    r_val = client.post(
        "/api/admin/validador",
        headers=h_admin,
        json={"id_validador": "CLIENTETORTAFREIDAMIAOTELESYSNFSE"},
    )
    assert r_val.status_code == 200
    assert r_val.json()["validacao"]["autorizado"] is False

    r_bloq = client.post(
        "/api/auth/login",
        headers=headers,
        json={"usuario": "operador", "senha": "1234"},
    )
    assert r_bloq.status_code == 403
    assert "bloqueado" in r_bloq.json()["detail"].lower()

    # 4. Status remoto muda para "ok" -> operador entra e respeita permissões!
    estado_remoto["status"] = "ok"
    r_ok = client.post(
        "/api/auth/login",
        headers=headers,
        json={"usuario": "operador", "senha": "1234"},
    )
    assert r_ok.status_code == 200
    tok_op = r_ok.json()["token_usuario"]
    h_op = {**headers, "X-Usuario-Token": tok_op}

    # Tem permissão em Notas -> 200
    assert client.get("/api/notas", headers=h_op).status_code == 200
    # NÃO tem permissão em Admin, Configurações ou Exportação -> 403
    assert client.get("/api/admin/dados", headers=h_op).status_code == 403
    assert client.post("/api/configuracoes/backup", headers=h_op).status_code == 403
    assert client.post("/api/exportacao/excel", headers=h_op, json={"nota_ids": [1]}).status_code == 403

    # Admin não pode ser excluído
    admin_id = next(u["id"] for u in r_criar.json()["usuarios"] if u["is_admin"])
    assert client.delete(f"/api/admin/usuarios/{admin_id}", headers=h_admin).status_code == 400
