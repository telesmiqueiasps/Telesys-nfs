"""Identificação única da máquina Windows (Hardware ID) para trava de licença e criptografia."""

from __future__ import annotations

import hashlib
import os
import platform
import uuid


def _ler_machine_guid_windows() -> str:
    if platform.system() != "Windows":
        return ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as chave:
            valor, _ = winreg.QueryValueEx(chave, "MachineGuid")
            return str(valor or "").strip()
    except Exception:
        return ""


def obter_machine_id() -> str:
    """Retorna um identificador determinístico e seguro desta máquina no formato TS-XXXX-XXXX-XXXX-XXXX.

    Pode ser sobrescrito em testes via variável de ambiente TELESYS_MACHINE_ID_TESTE.
    """
    sobrescrito = os.environ.get("TELESYS_MACHINE_ID_TESTE", "").strip()
    if sobrescrito:
        return sobrescrito

    guid = _ler_machine_guid_windows()
    base = "|".join(
        [
            "TELESYS-HWID-V1",
            guid or str(uuid.getnode()),
            platform.machine(),
            os.environ.get("PROCESSOR_IDENTIFIER", ""),
        ]
    )
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest().upper()[:16]
    return f"TS-{digest[0:4]}-{digest[4:8]}-{digest[8:12]}-{digest[12:16]}"
