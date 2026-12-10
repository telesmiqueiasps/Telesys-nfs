"""Testes automatizados da Fase 1: banco, migrações, backup, certificado A1, mTLS e API."""

from __future__ import annotations

import datetime as dt
import sqlite3
import tempfile
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.backup import criar_backup_banco, listar_backups
from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.config_repo import salvar_configuracao
from telesys_nfse.banco.repositorios.empresa_repo import (
    cadastrar_ou_atualizar_empresa,
    listar_empresas,
)
from telesys_nfse.certificado.gerenciador import (
    OID_ICP_BRASIL_CNPJ,
    ErroCertificado,
    carregar_e_validar_pfx,
    contexto_ssl_mtls,
)


class CofreMemoria:
    """Stub em memória do Cofre do Windows para não alterar credenciais reais nos testes."""

    def __init__(self) -> None:
        self._senha: str | None = None

    def salvar_senha(self, senha: str) -> None:
        self._senha = senha

    def obter_senha(self) -> str | None:
        return self._senha

    def remover_senha(self) -> None:
        self._senha = None


def _gerar_pfx_teste(
    *,
    senha: str = "SenhaForte@123",
    cn: str = "EMPRESA EXEMPLO LTDA:12345678000199",
    cnpj_oid: str | None = "12345678000199",
    dias_validade: int = 90,
    inicio_dias_atras: int = 1,
) -> bytes:
    """Gera um arquivo .pfx sintético em memória exclusivamente para testes automatizados."""
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    agora = dt.datetime.now(dt.timezone.utc)
    inicio = agora - dt.timedelta(days=inicio_dias_atras)
    fim = agora + dt.timedelta(days=dias_validade)

    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ICP-Brasil Teste"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
        ]
    )

    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(chave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(inicio)
        .not_valid_after(fim)
    )

    if cnpj_oid:
        # Encapsula CNPJ em DER UTF8String no OID ICP-Brasil 2.16.76.1.3.3
        valor_bytes = cnpj_oid.encode("utf-8")
        der_utf8 = bytes([0x0C, len(valor_bytes)]) + valor_bytes
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.OtherName(OID_ICP_BRASIL_CNPJ, der_utf8)]),
            critical=False,
        )

    cert = builder.sign(private_key=chave, algorithm=hashes.SHA256())
    return pkcs12.serialize_key_and_certificates(
        name=b"telesys-teste",
        key=chave,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(senha.encode("utf-8")),
    )


def test_migracoes_e_backup(tmp_path: Path) -> None:
    banco = tmp_path / "teste.db"
    aplicadas_1 = executar_migracoes(banco)
    assert aplicadas_1 == [1, 2, 3, 4, 5]

    # Idempotência
    aplicadas_2 = executar_migracoes(banco)
    assert aplicadas_2 == []

    with obter_conexao(banco) as conn:
        tabelas = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

    esperadas = {
        "schema_migrations",
        "configuracoes",
        "empresas",
        "documentos_dfe",
        "notas_fiscais",
        "eventos_nota",
        "controle_nsu",
        "log_sincronizacao",
    }
    assert esperadas.issubset(tabelas)

    # Backup consistente
    dir_backups = tmp_path / "backups"
    info_backup = criar_backup_banco(banco, dir_backups)
    assert Path(info_backup["caminho"]).exists()
    assert len(listar_backups(dir_backups)) == 1


def test_config_recusa_gravar_senha_no_banco(tmp_path: Path) -> None:
    banco = tmp_path / "teste.db"
    executar_migracoes(banco)

    with pytest.raises(ValueError):
        salvar_configuracao("senha_certificado", "segredo", banco)


def test_empresas_suporta_cnpj_alfanumerico_e_valida_raiz(tmp_path: Path) -> None:
    banco = tmp_path / "teste.db"
    executar_migracoes(banco)

    matriz = cadastrar_ou_atualizar_empresa(
        cnpj="12.ABC.345/0001-99",
        razao_social="Telesys Matriz",
        tipo="MATRIZ",
        caminho_banco=banco,
    )
    assert matriz["cnpj"] == "12ABC345000199"
    assert matriz["raiz_cnpj"] == "12ABC345"

    filial = cadastrar_ou_atualizar_empresa(
        cnpj="12ABC345000280",
        razao_social="Telesys Filial",
        tipo="FILIAL",
        raiz_esperada="12ABC345",
        caminho_banco=banco,
    )
    assert filial["tipo"] == "FILIAL"

    with pytest.raises(ValueError, match="mesma raiz"):
        cadastrar_ou_atualizar_empresa(
            cnpj="99999999000100",
            razao_social="Outra Empresa",
            tipo="FILIAL",
            raiz_esperada="12ABC345",
            caminho_banco=banco,
        )

    assert len(listar_empresas(banco)) == 2


def test_certificado_validacao_alertas_e_mtls_sem_residuo(tmp_path: Path) -> None:
    pfx_ok = _gerar_pfx_teste(dias_validade=90)
    info = carregar_e_validar_pfx(pfx_ok, "SenhaForte@123")
    assert info.titular == "EMPRESA EXEMPLO LTDA"
    assert info.cnpj == "12345678000199"
    assert info.raiz_cnpj == "12345678"
    assert info.vencido is False
    assert info.alerta_vencimento is False

    # Alerta de 30 dias
    pfx_alerta = _gerar_pfx_teste(dias_validade=15)
    info_alerta = carregar_e_validar_pfx(pfx_alerta, "SenhaForte@123")
    assert info_alerta.vencido is False
    assert info_alerta.alerta_vencimento is True

    # Vencido
    pfx_vencido = _gerar_pfx_teste(dias_validade=-2, inicio_dias_atras=30)
    info_vencido = carregar_e_validar_pfx(pfx_vencido, "SenhaForte@123")
    assert info_vencido.vencido is True
    assert info_vencido.alerta_vencimento is True

    # Senha errada
    with pytest.raises(ErroCertificado):
        carregar_e_validar_pfx(pfx_ok, "SenhaIncorreta")

    # Contexto SSL mTLS não deixa arquivo temporário PEM no disco
    arq_pfx = tmp_path / "cert_teste.pfx"
    arq_pfx.write_bytes(pfx_ok)
    dir_tmp = Path(tempfile.gettempdir())
    antes = set(dir_tmp.glob("telesys_mtls_*.pem"))
    with contexto_ssl_mtls(arq_pfx, "SenhaForte@123") as ctx:
        assert ctx is not None
        # Mesmo durante o uso do contexto, o arquivo temporário já foi removido
        durante = set(dir_tmp.glob("telesys_mtls_*.pem"))
        assert durante == antes
    depois = set(dir_tmp.glob("telesys_mtls_*.pem"))
    assert depois == antes


def test_api_token_certificado_filiais_e_backup(tmp_path: Path) -> None:
    banco = tmp_path / "api_teste.db"
    cofre = CofreMemoria()
    token = "token-teste-seguro-123"
    app = criar_app(
        token_sessao=token,
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        cofre_senhas=cofre,  # type: ignore[arg-type]
        exigir_login_usuario=False,
    )
    client = TestClient(app)
    headers = {"X-Telesys-Token": token}

    # Sem token -> 401
    assert client.get("/api/saude").status_code == 401
    assert client.get("/api/saude", headers={"X-Telesys-Token": "errado"}).status_code == 401

    # Com token -> 200
    resp_saude = client.get("/api/saude", headers=headers)
    assert resp_saude.status_code == 200
    assert resp_saude.json()["desenvolvedor"] == "Miquéias Teles"

    # Upload certificado
    pfx = _gerar_pfx_teste(senha="Segredo@2026")
    resp_cert = client.post(
        "/api/configuracoes/certificado",
        headers=headers,
        files={"arquivo": ("empresa.pfx", pfx, "application/x-pkcs12")},
        data={"senha": "Segredo@2026"},
    )
    assert resp_cert.status_code == 200
    assert cofre.obter_senha() == "Segredo@2026"

    # Garante que a senha nunca foi gravada no arquivo SQLite
    conteudo_bruto_banco = banco.read_bytes()
    assert b"Segredo@2026" not in conteudo_bruto_banco

    # Matriz cadastrada automaticamente + inclusão de filial da mesma raiz
    resp_filial = client.post(
        "/api/configuracoes/empresas",
        headers=headers,
        json={"cnpj": "12.345.678/0002-70", "razao_social": "Filial Sul", "tipo": "FILIAL"},
    )
    assert resp_filial.status_code == 200
    assert len(resp_filial.json()["empresas"]) == 2

    # Filial de outra raiz é bloqueada
    resp_invalida = client.post(
        "/api/configuracoes/empresas",
        headers=headers,
        json={"cnpj": "98.765.432/0001-10", "razao_social": "Terceiro", "tipo": "FILIAL"},
    )
    assert resp_invalida.status_code == 400

    # Backup pela API
    resp_backup = client.post("/api/configuracoes/backup", headers=headers)
    assert resp_backup.status_code == 200
    assert len(resp_backup.json()["backups"]) == 1

    # Remoção do certificado limpa o cofre
    resp_del = client.delete("/api/configuracoes/certificado", headers=headers)
    assert resp_del.status_code == 200
    assert cofre.obter_senha() is None
