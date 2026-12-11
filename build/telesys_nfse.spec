# -*- mode: python ; coding: utf-8 -*-
"""Spec completo do PyInstaller para o Telesys Notas (.exe) com todas as dependências intactas."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

RAIZ = Path(SPECPATH).resolve().parent

a = Analysis(
    [str(RAIZ / "main.py")],
    pathex=[str(RAIZ / "src")],
    binaries=[],
    datas=[
        (str(RAIZ / "icons"), "icons"),
        (str(RAIZ / "src" / "telesys_nfse" / "web"), "telesys_nfse/web"),
    ],
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "keyring.backends.Windows",
        *collect_submodules("reportlab.graphics.barcode"),
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TelesysNotas",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=str(RAIZ / "icons" / "logo.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="TelesysNotas",
)
