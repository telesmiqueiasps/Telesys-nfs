"""Armazenamento seguro da senha do certificado no Cofre do Windows (keyring/DPAPI)."""

from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

from telesys_nfse.config import SERVICO_KEYRING

CHAVE_SENHA_CERTIFICADO = "certificado_a1_senha"


class CofreSenhas:
    """Interface para salvar e recuperar a senha do certificado fora do banco e dos logs."""

    def __init__(self, servico: str = SERVICO_KEYRING) -> None:
        self._servico = servico

    def salvar_senha(self, senha: str) -> None:
        if not senha:
            raise ValueError("A senha do certificado não pode estar vazia.")
        keyring.set_password(self._servico, CHAVE_SENHA_CERTIFICADO, senha)

    def obter_senha(self) -> str | None:
        return keyring.get_password(self._servico, CHAVE_SENHA_CERTIFICADO)

    def remover_senha(self) -> None:
        try:
            keyring.delete_password(self._servico, CHAVE_SENHA_CERTIFICADO)
        except PasswordDeleteError:
            pass
