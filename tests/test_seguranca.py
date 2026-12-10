"""Testes automatizados de segurança: AES-256-GCM, selo HMAC anti-adulteração, Hardware ID e Ed25519."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.auth.validador import validar_licenca_assinada_ed25519
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.config_repo import obter_configuracao, salvar_configuracao
from telesys_nfse.banco.repositorios.usuario_repo import autenticar_usuario, criar_usuario
from telesys_nfse.seguranca.cofre_local import (
    PREFIXO_XML_CIFRADO,
    ErroIntegridadeBanco,
    cifrar_xml,
    decifrar_xml,
)
from telesys_nfse.seguranca.licenca_ed25519 import (
    ErroLicencaAssinada,
    assinar_token_licenca,
    gerar_par_chaves_ed25519,
    verificar_token_licenca,
)
from telesys_nfse.seguranca.manutencao_banco import (
    criptografar_xmls_pendentes_banco,
    status_criptografia_banco,
)


def test_criptografia_aes256_gcm_xml_e_migracao_legado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELESYS_CHAVE_MESTRA_HEX", "11" * 32)
    xml_original = '<?xml version="1.0"?><NFe><xNome>EMPRESA TESTE &amp; CIA</xNome></NFe>'

    cifrado = cifrar_xml(xml_original)
    assert cifrado.startswith(PREFIXO_XML_CIFRADO)
    assert "EMPRESA TESTE" not in cifrado
    assert decifrar_xml(cifrado) == xml_original

    # Adulterar 1 caractere do texto cifrado deve falhar a autenticação GCM
    adulterado = cifrado[:-2] + ("AA" if not cifrado.endswith("AA") else "BB")
    with pytest.raises(ErroIntegridadeBanco):
        decifrar_xml(adulterado)

    # Migração em lote de XML legado em texto claro no SQLite
    banco = tmp_path / "telesys_cripto.db"
    executar_migracoes(banco)
    with obter_conexao(banco) as conn:
        conn.execute(
            """
            INSERT INTO documentos_dfe (
                tipo_servico, ambiente, cnpj_consulta, nsu, tipo_documento,
                xml_original, hash_xml, data_recebimento
            )
            VALUES ('NFE', 'producao', '11222333000181', 1, 'COMPLETA', ?, 'hash1', '2026-12-10T10:00:00Z')
            """,
            (xml_original,),
        )
    assert status_criptografia_banco(banco)["texto_claro"] == 1
    res = criptografar_xmls_pendentes_banco(banco)
    assert res["criptografados_agora"] == 1
    assert res["texto_claro"] == 0
    assert res["percentual_cifrado"] == 100


def test_selo_hmac_detecta_adulteracao_externa_sqlite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELESYS_CHAVE_MESTRA_HEX", "22" * 32)
    banco = tmp_path / "telesys_hmac.db"
    executar_migracoes(banco)

    u = criar_usuario(usuario="operador", nome="Operador", senha="1234", caminho_banco=banco)
    assert autenticar_usuario("operador", "1234", banco) is not None

    # Simula usuário ou agente de IA editando o SQLite diretamente para virar admin!
    with obter_conexao(banco) as conn:
        conn.execute("UPDATE usuarios SET is_admin = 1 WHERE id = ?", (u["id"],))

    with pytest.raises(ErroIntegridadeBanco):
        autenticar_usuario("operador", "1234", banco)

    # Simula edição direta de id_validador no SQLite
    salvar_configuracao("id_validador", "CLIENTE_REAL", banco)
    assert obter_configuracao("id_validador", caminho_banco=banco) == "CLIENTE_REAL"
    with obter_conexao(banco) as conn:
        conn.execute("UPDATE configuracoes SET valor = 'CLIENTE_FALSO' WHERE chave = 'id_validador'")

    with pytest.raises(ErroIntegridadeBanco):
        obter_configuracao("id_validador", caminho_banco=banco)


def test_licenca_assinada_ed25519_e_trava_machine_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELESYS_CHAVE_MESTRA_HEX", "33" * 32)
    monkeypatch.setenv("TELESYS_MACHINE_ID_TESTE", "TS-AAAA-BBBB-CCCC-DDDD")

    priv_b64, pub_b64 = gerar_par_chaves_ed25519()
    priv_falsa, _ = gerar_par_chaves_ed25519()
    agora = int(time.time())

    # 1. Token válido para esta máquina
    token_ok = assinar_token_licenca(
        {"id": "CLI01", "machine_id": "TS-AAAA-BBBB-CCCC-DDDD", "status": "ok", "exp": agora + 3600},
        priv_b64,
    )
    ver = verificar_token_licenca(
        token_ok, pub_b64, id_esperado="CLI01", machine_id_esperado="TS-AAAA-BBBB-CCCC-DDDD"
    )
    assert ver["status"] == "ok"

    # 2. Token assinado com chave privada falsa deve ser rejeitado
    token_falso = assinar_token_licenca(
        {"id": "CLI01", "machine_id": "TS-AAAA-BBBB-CCCC-DDDD", "status": "ok", "exp": agora + 3600},
        priv_falsa,
    )
    with pytest.raises(ErroLicencaAssinada):
        verificar_token_licenca(
            token_falso, pub_b64, id_esperado="CLI01", machine_id_esperado="TS-AAAA-BBBB-CCCC-DDDD"
        )

    # 3. Token de outra máquina (cópia do .exe) deve ser rejeitado
    with pytest.raises(ErroLicencaAssinada):
        verificar_token_licenca(
            token_ok, pub_b64, id_esperado="CLI01", machine_id_esperado="TS-OUTR-AMAQ-UINA-9999"
        )

    # 4. Token expirado deve ser rejeitado
    token_exp = assinar_token_licenca(
        {"id": "CLI01", "machine_id": "TS-AAAA-BBBB-CCCC-DDDD", "status": "ok", "exp": agora - 10},
        priv_b64,
    )
    with pytest.raises(ErroLicencaAssinada):
        verificar_token_licenca(
            token_exp, pub_b64, id_esperado="CLI01", machine_id_esperado="TS-AAAA-BBBB-CCCC-DDDD"
        )

    # 5. Fluxo HTTP com validar_licenca_assinada_ed25519 + fallback offline com cache assinado
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "token": token_ok})

    res_on = validar_licenca_assinada_ed25519(
        "CLI01",
        machine_id="TS-AAAA-BBBB-CCCC-DDDD",
        chave_publica_b64=pub_b64,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert res_on.autorizado is True
    assert res_on.token_assinado == token_ok

    # Sem internet, token válido em cache libera offline
    def handler_erro(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede")

    res_off = validar_licenca_assinada_ed25519(
        "CLI01",
        machine_id="TS-AAAA-BBBB-CCCC-DDDD",
        chave_publica_b64=pub_b64,
        token_cache=token_ok,
        http_client=httpx.Client(transport=httpx.MockTransport(handler_erro)),
    )
    assert res_off.autorizado is True

    # 6. Login API bloqueia com 403 se o banco foi adulterado
    banco = tmp_path / "telesys_api_seg.db"
    executar_migracoes(banco)
    criar_usuario(usuario="ana", nome="Ana", senha="1234", caminho_banco=banco)
    with obter_conexao(banco) as conn:
        conn.execute("UPDATE usuarios SET is_admin = 1 WHERE usuario = 'ana'")

    token_sessao = "tok-seg-api"
    app = criar_app(
        token_sessao=token_sessao,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=True,
    )
    client = TestClient(app)
    r = client.post(
        "/api/auth/login",
        json={"usuario": "ana", "senha": "1234"},
        headers={"X-Telesys-Token": token_sessao},
    )
    assert r.status_code == 403
    assert "integridade" in r.json()["detail"].lower()
