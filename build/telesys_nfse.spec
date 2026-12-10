# -*- mode: python ; coding: utf-8 -*-
"""Spec do PyInstaller para empacotamento do Telesys NFSe (.exe) com ícone e assets offline."""

from pathlib import Path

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
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "keyring.backends.Windows",
        "reportlab.graphics.barcode.code128",
        "reportlab.graphics.barcode.common",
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
    name="TelesysNFSe",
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
    name="TelesysNFSe",
)
