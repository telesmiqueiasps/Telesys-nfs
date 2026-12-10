"""Testes da sincronização automática ao iniciar e do botão seguro de atualização para usuário comum."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.banco.migracoes import executar_migracoes
from telesys_nfse.banco.repositorios.config_repo import salvar_configuracao
from telesys_nfse.banco.repositorios.usuario_repo import criar_usuario
from telesys_nfse.nfe.atualizador_erp import (
    calcular_periodos_inicializacao,
    sincronizar_erp_ao_iniciar,
)
from tests.test_cte_parser_e_importacao import XML_CTE_FICTICIO
from tests.test_nfe_parser_e_importacao import XML_COMPLETA


def test_calcular_periodos_inicializacao_virada_mes_e_ano() -> None:
    assert calcular_periodos_inicializacao(date(2026, 12, 15)) == [(2026, 12)]
    assert calcular_periodos_inicializacao(date(2026, 12, 5)) == [(2026, 12), (2026, 11)]
    assert calcular_periodos_inicializacao(date(2027, 1, 3)) == [(2027, 1), (2026, 12)]


def test_sincronizar_erp_ao_iniciar_importa_virada_e_tolera_pasta_offline(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("TELESYS_CHAVE_MESTRA_HEX", "ab" * 32)
    banco = tmp_path / "erp_inicio.db"
    executar_migracoes(banco)

    pasta_nfe = tmp_path / "NFe-XML" / "07424022000128"
    (pasta_nfe / "2026" / "12-Dez" / "09").mkdir(parents=True)
    (pasta_nfe / "2026" / "12-Dez" / "09" / "nfe_teste.xml").write_text(
        XML_COMPLETA, encoding="utf-8"
    )

    pasta_cte = tmp_path / "CTe-XML" / "07424022000128"
    (pasta_cte / "2026" / "12-Dez" / "09").mkdir(parents=True)
    (pasta_cte / "2026" / "12-Dez" / "09" / "cte_teste.xml").write_text(
        XML_CTE_FICTICIO, encoding="utf-8"
    )

    salvar_configuracao("pasta_xml_nfe", str(pasta_nfe), banco)
    salvar_configuracao("ambiente_nfe", "producao", banco)
    salvar_configuracao("pasta_xml_cte", str(pasta_cte), banco)
    salvar_configuracao("ambiente_cte", "producao", banco)

    # Dia 03/01/2027 deve verificar 2027-01 e 2026-12 automaticamente
    res = sincronizar_erp_ao_iniciar(caminho_banco=banco, hoje=date(2027, 1, 3))
    assert res["executado"] is True
    assert res["nfe"]["status"] == "OK"
    assert res["nfe"]["novas_notas"] == 1
    assert res["cte"]["status"] == "OK"
    assert res["cte"]["novas_notas"] == 1
    assert res["total_novas_notas"] == 2

    # Se a pasta de rede ficar offline, não deve gerar exceção
    salvar_configuracao("pasta_xml_nfe", str(tmp_path / "REDE_OFFLINE_INEXISTENTE"), banco)
    res_offline = sincronizar_erp_ao_iniciar(caminho_banco=banco, hoje=date(2027, 1, 3))
    assert res_offline["nfe"]["status"] == "INDISPONIVEL"
    assert res_offline["cte"]["status"] == "OK"
    assert res_offline["total_novas_notas"] == 0


def test_usuario_comum_sem_sincronizacao_atualiza_nfe_e_cte_pela_api(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("TELESYS_CHAVE_MESTRA_HEX", "cd" * 32)
    banco = tmp_path / "erp_api.db"
    executar_migracoes(banco)

    pasta_nfe = tmp_path / "NFe-XML" / "07424022000128"
    (pasta_nfe / "2026" / "12-Dez" / "09").mkdir(parents=True)
    (pasta_nfe / "2026" / "12-Dez" / "09" / "nfe_1.xml").write_text(XML_COMPLETA, encoding="utf-8")

    pasta_cte = tmp_path / "CTe-XML" / "07424022000128"
    (pasta_cte / "2026" / "12-Dez" / "09").mkdir(parents=True)
    (pasta_cte / "2026" / "12-Dez" / "09" / "cte_1.xml").write_text(
        XML_CTE_FICTICIO, encoding="utf-8"
    )

    salvar_configuracao("pasta_xml_nfe", str(pasta_nfe), banco)
    salvar_configuracao("ambiente_nfe", "producao", banco)
    salvar_configuracao("pasta_xml_cte", str(pasta_cte), banco)
    salvar_configuracao("ambiente_cte", "producao", banco)

    # Usuário comum: tem apenas "notas" (NÃO tem "sincronizacao" nem "configuracoes")
    user_comum = criar_usuario(
        usuario="operador",
        nome="Operador Fiscal",
        senha="SenhaForte123!",
        permissoes={
            "painel": False,
            "notas": True,
            "nfe": False,
            "sincronizacao": False,
            "configuracoes": False,
            "pdf": True,
            "exportacao": False,
        },
        caminho_banco=banco,
    )
    user_restrito = criar_usuario(
        usuario="somente_painel",
        nome="Somente Painel",
        senha="SenhaForte123!",
        permissoes={
            "painel": True,
            "notas": False,
            "nfe": False,
            "sincronizacao": False,
            "configuracoes": False,
            "pdf": False,
            "exportacao": False,
        },
        caminho_banco=banco,
    )

    app = criar_app(
        token_sessao="tok-erp",
        caminho_banco=banco,
        diretorio_backups=tmp_path / "backups",
        diretorio_certificados=tmp_path / "certs",
        exigir_login_usuario=True,
    )
    app.state.sessoes_usuario["sessao-operador"] = user_comum
    app.state.sessoes_usuario["sessao-restrito"] = user_restrito
    client = TestClient(app)

    headers_op = {
        "X-Telesys-Token": "tok-erp",
        "X-Usuario-Token": "sessao-operador",
    }
    headers_restrito = {
        "X-Telesys-Token": "tok-erp",
        "X-Usuario-Token": "sessao-restrito",
    }

    # Usuário comum consegue atualizar NF-e da pasta configurada
    r_nfe = client.post(
        "/api/nfe/atualizar-pasta-usuario",
        json={"ano": 2026, "mes": 12},
        headers=headers_op,
    )
    assert r_nfe.status_code == 200
    assert r_nfe.json()["novas_notas"] == 1

    # Segunda chamada no mesmo mês não duplica
    r_nfe_2 = client.post(
        "/api/nfe/atualizar-pasta-usuario",
        json={"ano": 2026, "mes": 12},
        headers=headers_op,
    )
    assert r_nfe_2.status_code == 200
    assert r_nfe_2.json()["novas_notas"] == 0
    assert "Tudo atualizado" in r_nfe_2.json()["mensagem"]

    # Usuário comum consegue atualizar CT-e da pasta configurada
    r_cte = client.post(
        "/api/cte/atualizar-pasta-usuario",
        json={"ano": 2026, "mes": 12},
        headers=headers_op,
    )
    assert r_cte.status_code == 200
    assert r_cte.json()["novas_notas"] == 1

    # Usuário sem permissão de notas/nfe é bloqueado no botão de atualização
    r_bloqueado = client.post(
        "/api/nfe/atualizar-pasta-usuario",
        json={"ano": 2026, "mes": 12},
        headers=headers_restrito,
    )
    assert r_bloqueado.status_code == 403
