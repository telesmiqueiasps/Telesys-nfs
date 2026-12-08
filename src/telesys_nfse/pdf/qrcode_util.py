"""Geração de QR Code de consulta pública da NFS-e para o DANFSe."""

from __future__ import annotations

from io import BytesIO

import qrcode
from reportlab.lib.utils import ImageReader


def montar_url_consulta_nfse(chave_acesso: str, tipo_ambiente: str = "1") -> str:
    """Monta a URL oficial de consulta pública da NFS-e pela chave de acesso."""
    chave = (chave_acesso or "").strip()
    if str(tipo_ambiente) == "2":
        return f"https://www.producaorestrita.nfse.gov.br/ConsultaPublica/?tpc=1&chave={chave}"
    return f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={chave}"


def gerar_qrcode_reader(url: str) -> ImageReader:
    """Gera uma imagem QR Code em memória pronta para desenho no ReportLab."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=1,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return ImageReader(buffer)
