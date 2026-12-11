"""Ponto de entrada desktop do Telesys NFSe (FastAPI em 127.0.0.1 + janela pywebview)."""

from __future__ import annotations

import base64
import ctypes
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn
import webview

from telesys_nfse.api.servidor import criar_app
from telesys_nfse.config import NOME_APLICACAO, gerar_token_sessao, obter_diretorio_icons


class PonteDesktop:
    """API Python exposta exclusivamente para a janela pywebview."""

    def __init__(self, token_sessao: str) -> None:
        self._token_sessao = token_sessao
        self._janela: webview.Window | None = None

    def vincular_janela(self, janela: webview.Window) -> None:
        self._janela = janela

    def obter_token(self) -> str:
        """Entrega o token de sessão apenas ao contexto interno da janela desktop."""
        return self._token_sessao

    def salvar_arquivo_base64(
        self,
        nome_sugerido: str,
        conteudo_base64: str,
        tipo_filtro: str = "Arquivos PDF (*.pdf)",
    ) -> dict:
        """Abre a janela nativa 'Salvar como...' do Windows e grava o arquivo escolhido."""
        if self._janela is None:
            return {"salvo": False, "cancelado": False, "mensagem": "Janela desktop indisponível."}

        pasta_inicial = str(Path.home() / "Downloads")
        tipo_dialogo = getattr(webview, "FileDialog", None)
        modo_salvar = tipo_dialogo.SAVE if tipo_dialogo is not None else webview.SAVE_DIALOG

        resultado = self._janela.create_file_dialog(
            modo_salvar,
            directory=pasta_inicial,
            save_filename=nome_sugerido,
            file_types=(tipo_filtro, "Todos os arquivos (*.*)"),
        )
        if not resultado:
            return {"salvo": False, "cancelado": True, "caminho": None}

        caminho_str = resultado[0] if isinstance(resultado, (list, tuple)) else str(resultado)
        destino = Path(caminho_str)
        destino.write_bytes(base64.b64decode(conteudo_base64))
        return {"salvo": True, "cancelado": False, "caminho": str(destino)}


def _encontrar_porta_livre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _aguardar_servidor(porta: int, timeout_s: float = 10.0) -> None:
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout_s:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=0.25):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Não foi possível iniciar o servidor local do Telesys Notas.")


def _configurar_appid_windows() -> None:
    """Define AppUserModelID próprio no Windows para o ícone da barra de tarefas não herdar o python.exe."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Telesys.Notas.Desktop")
    except Exception:
        pass


def _aplicar_icone_janela_windows(janela: webview.Window, caminho_ico: Path) -> bool:
    """Aplica icons/logo.ico na barra de título, Alt+Tab e barra de tarefas no Windows."""
    if sys.platform != "win32" or not caminho_ico.exists():
        return False

    ico_str = str(caminho_ico.resolve())
    aplicado = False

    # 1. Via WinForms (pywebview usa Form .NET no Windows)
    try:
        nativo = getattr(janela, "native", None)
        if nativo is not None:
            import System.Drawing  # type: ignore[import-not-found]

            icone_dotnet = System.Drawing.Icon(ico_str)
            if getattr(nativo, "InvokeRequired", False):
                from System import Action  # type: ignore[import-not-found]

                nativo.Invoke(Action(lambda: setattr(nativo, "Icon", icone_dotnet)))
            else:
                nativo.Icon = icone_dotnet
            aplicado = True
    except Exception:
        pass

    # 2. Via Win32 WM_SETICON (garante ícone pequeno e grande na barra de tarefas e Alt+Tab)
    try:
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        LR_DEFAULTSIZE = 0x00000040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1

        hwnd = 0
        nativo = getattr(janela, "native", None)
        if nativo is not None and hasattr(nativo, "Handle"):
            hwnd = int(nativo.Handle.ToInt64())
        if not hwnd:
            hwnd = int(user32.FindWindowW(None, NOME_APLICACAO) or 0)

        if hwnd:
            hicon_big = user32.LoadImageW(0, ico_str, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            hicon_small = user32.LoadImageW(0, ico_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if not hicon_big:
                hicon_big = user32.LoadImageW(0, ico_str, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if hicon_big:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
                aplicado = True
            if hicon_small:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                aplicado = True
    except Exception:
        pass

    return aplicado


def iniciar_aplicacao() -> None:
    """Inicializa o backend FastAPI em thread daemon e abre a janela desktop pywebview."""
    _configurar_appid_windows()

    token = gerar_token_sessao()
    porta = _encontrar_porta_livre()
    app = criar_app(token_sessao=token)

    config_uvicorn = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=porta,
        ws="none",
        log_level="warning",
        access_log=False,
    )
    servidor = uvicorn.Server(config_uvicorn)
    servidor.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread_api = threading.Thread(target=servidor.run, daemon=True)
    thread_api.start()

    _aguardar_servidor(porta)

    caminho_ico = obter_diretorio_icons() / "logo.ico"

    ponte = PonteDesktop(token)
    janela = webview.create_window(
        title=NOME_APLICACAO,
        url=f"http://127.0.0.1:{porta}/",
        js_api=ponte,
        width=1280,
        height=800,
        min_size=(960, 620),
        maximized=True,
    )
    ponte.vincular_janela(janela)

    def _ao_exibir() -> None:
        _aplicar_icone_janela_windows(janela, caminho_ico)
        try:
            janela.maximize()
        except Exception:
            pass

    janela.events.shown += _ao_exibir

    try:
        webview.start(
            func=_ao_exibir,
            icon=str(caminho_ico) if caminho_ico.exists() else None,
            debug=False,
        )
    finally:
        servidor.should_exit = True
        thread_api.join(timeout=2.0)


if __name__ == "__main__":
    iniciar_aplicacao()
