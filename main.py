"""Atalho de inicialização do Telesys NFSe."""

from __future__ import annotations

import sys
from pathlib import Path

# Garante que src/ esteja no sys.path ao executar diretamente via `python main.py`
RAIZ = Path(__file__).resolve().parent
SRC = RAIZ / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telesys_nfse.app import iniciar_aplicacao

if __name__ == "__main__":
    iniciar_aplicacao()
