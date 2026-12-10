"""Gera um par de chaves Ed25519 exclusivo para o proprietário configurar o validador assinado.

Execute uma única vez no terminal:
    .venv\\Scripts\\python.exe validador_netlify\\gerar_chaves_ed25519.py

NUNCA compartilhe nem suba a CHAVE PRIVADA para o GitHub!
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from telesys_nfse.seguranca.licenca_ed25519 import gerar_par_chaves_ed25519


def main() -> None:
    priv, pub = gerar_par_chaves_ed25519()
    print("=" * 72)
    print("PAR DE CHAVES ED25519 GERADO COM SUCESSO")
    print("=" * 72)
    print("\n1) CHAVE PRIVADA (colocar SOMENTE no painel do Netlify em Environment Variables):")
    print("   Nome da variável: TELESYS_ED25519_PRIVATE_KEY")
    print(f"   Valor:            {priv}")
    print("\n2) CHAVE PÚBLICA (colar na aba Admin do Telesys em 'Chave Pública Ed25519'):")
    print(f"   Valor:            {pub}")
    print("\nATENÇÃO: Guarde a chave privada em local seguro (ex.: cofre de senhas).")
    print("         Nunca envie a chave privada para clientes nem para repositórios Git.")
    print("=" * 72)


if __name__ == "__main__":
    main()
