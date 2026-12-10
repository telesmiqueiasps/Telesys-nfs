# -*- mode: python ; coding: utf-8 -*-
"""Spec otimizado do PyInstaller para o Telesys Notas (.exe) apenas com o necessário."""

from pathlib import Path

RAIZ = Path(SPECPATH).resolve().parent

# Módulos não utilizados em tempo de execução (reduz tamanho do pacote e do instalador)
MODULOS_EXCLUIDOS = [
    # Ferramentas de teste, desenvolvimento e empacotamento
    "pytest",
    "_pytest",
    "pluggy",
    "iniconfig",
    "Pygments",
    "pygments",
    "setuptools",
    "pkg_resources",
    "pip",
    "pyinstaller",
    "PyInstaller",
    "pefile",
    "altgraph",
    "opentelemetry",
    # Stdlib pesada não utilizada
    "tkinter",
    "_tkinter",
    "turtle",
    "unittest",
    "pydoc",
    "doctest",
    "pdb",
    "test",
    "lib2to3",
    "venv",
    "ensurepip",
    "idlelib",
    "xmlrpc",
    # Submódulos pesados do lxml não utilizados (usamos apenas lxml.etree)
    "lxml.objectify",
    "lxml.html",
    "lxml.sax",
    "lxml.isoschematron",
    "lxml.builder",
    "lxml.cssselect",
    # Plugins pesados do Pillow não utilizados (usamos apenas PNG/BMP/JPEG básico em QR/PDF)
    "PIL._avif",
    "PIL.AvifImagePlugin",
    "PIL._webp",
    "PIL.WebPImagePlugin",
    "PIL._imagingcms",
    "PIL.ImageCms",
    "PIL._imagingtk",
    "PIL.ImageTk",
    "PIL._imagingmorph",
    "PIL._imagingmath",
    "PIL._imagingft",
    "PIL.ImageFont",
    # Backends de outros sistemas operacionais do pywebview (alvo exclusivo: Windows x64)
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.android",
    "webview.platforms.cef",
    # Recursos do uvicorn não utilizados (sem WebSockets nem reload em produção)
    "uvicorn.protocols.websockets",
    "uvicorn.supervisors",
    "watchfiles",
    "websockets",
    "wsproto",
]

a = Analysis(
    [str(RAIZ / "main.py")],
    pathex=[str(RAIZ / "src")],
    binaries=[],
    datas=[
        (str(RAIZ / "icons" / "logo.png"), "icons"),
        (str(RAIZ / "icons" / "logo.ico"), "icons"),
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
    excludes=MODULOS_EXCLUIDOS,
    noarchive=False,
)

# Remove binários/dados extras puxados por hooks automáticos que não são usados no Windows x64
_BINARIOS_IGNORAR = (
    "_avif",
    "_webp",
    "_imagingcms",
    "_imagingft",
    "_imagingtk",
    "objectify",
    "lxml\\html",
    "lxml/html",
    "win-arm64",
    "win-x86",
    "webbrowserinterop.x86",
    "pywebview-android.jar",
)

_DADOS_IGNORAR = (
    "python.runtime.xml",
    "pywebview-android.jar",
    "win-arm64",
    "win-x86",
    "webbrowserinterop.x86",
    "archivo-vietnamese.woff2",
)


def _manter_item(destino: str, padroes: tuple[str, ...]) -> bool:
    norm = destino.lower().replace("/", "\\")
    return not any(p.replace("/", "\\") in norm for p in padroes)


a.binaries = [b for b in a.binaries if _manter_item(b[0], _BINARIOS_IGNORAR)]
a.datas = [d for d in a.datas if _manter_item(d[0], _DADOS_IGNORAR)]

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
