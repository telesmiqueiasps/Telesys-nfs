"""Utilitários de diagnóstico e criptografia em lote dos XMLs no banco SQLite."""

from __future__ import annotations

from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.seguranca.cofre_local import PREFIXO_XML_CIFRADO, cifrar_xml


def status_criptografia_banco(caminho_banco: Path | None = None) -> dict[str, int]:
    """Retorna quantos XMLs estão cifrados com AES-256-GCM e quantos ainda estão em texto claro."""
    with obter_conexao(caminho_banco) as conn:
        total = int(conn.execute("SELECT COUNT(*) AS c FROM documentos_dfe").fetchone()["c"])
        cifrados = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM documentos_dfe WHERE xml_original LIKE ?",
                (f"{PREFIXO_XML_CIFRADO}%",),
            ).fetchone()["c"]
        )
    claro = max(0, total - cifrados)
    pct = int((cifrados / total) * 100) if total > 0 else 100
    return {
        "total_xmls": total,
        "cifrados": cifrados,
        "texto_claro": claro,
        "percentual_cifrado": pct,
    }


def criptografar_xmls_pendentes_banco(caminho_banco: Path | None = None) -> dict[str, int]:
    """Criptografa com AES-256-GCM todos os XMLs em texto claro já existentes em documentos_dfe."""
    convertidos = 0
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            "SELECT id, xml_original FROM documentos_dfe WHERE xml_original NOT LIKE ?",
            (f"{PREFIXO_XML_CIFRADO}%",),
        ).fetchall()
        for r in rows:
            xml_claro = str(r["xml_original"] or "")
            if not xml_claro:
                continue
            cifrado = cifrar_xml(xml_claro)
            conn.execute("UPDATE documentos_dfe SET xml_original = ? WHERE id = ?", (cifrado, int(r["id"])))
            convertidos += 1
    st = status_criptografia_banco(caminho_banco)
    st["criptografados_agora"] = convertidos
    return st
