"""Exportação dos XMLs originais íntegros (e eventos vinculados) em arquivo ZIP."""

from __future__ import annotations

import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import normalizar_cnpj
from telesys_nfse.seguranca.cofre_local import decifrar_xml


def sugerir_nome_zip_xml(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysNFSe_XMLs_{cnpj_limpo}_{per}.zip"


def gerar_zip_xmls_bytes(
    nota_ids: list[int],
    caminho_banco: Path | None = None,
) -> bytes:
    """Empacota os XMLs originais sem alterações das notas selecionadas e seus eventos em ZIP."""
    if not nota_ids:
        raise ValueError("Nenhuma nota informada para exportação de XMLs.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT n.id, n.ambiente, n.numero, n.chave_acesso, d.xml_original
            FROM notas_fiscais n
            LEFT JOIN documentos_dfe d ON d.id = n.documento_dfe_id
            WHERE n.id IN ({placeholders})
            ORDER BY COALESCE(n.competencia, substr(n.data_emissao, 1, 10)) ASC,
                     CAST(COALESCE(n.numero, '0') AS INTEGER) ASC
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

        if not rows:
            raise ValueError("Nenhuma nota encontrada no banco para exportação.")

        buffer = BytesIO()
        adicionados = 0
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for r in rows:
                xml_orig = decifrar_xml(r["xml_original"])
                if not xml_orig:
                    continue
                numero = str(r["numero"] or r["id"]).replace("/", "_")
                chave = str(r["chave_acesso"] or r["id"])
                nome_xml = f"NFSe_{numero}_{chave}.xml"
                zf.writestr(nome_xml, str(xml_orig).encode("utf-8"))
                adicionados += 1

                # Inclui também os XMLs de eventos vinculados à nota, se existirem
                eventos = conn.execute(
                    """
                    SELECT e.tipo_evento, e.sequencia, d.xml_original
                    FROM eventos_nota e
                    JOIN documentos_dfe d ON d.id = e.documento_dfe_id
                    WHERE e.ambiente = ? AND e.chave_acesso = ?
                    ORDER BY e.id ASC
                    """,
                    (r["ambiente"], r["chave_acesso"]),
                ).fetchall()
                for ev in eventos:
                    xml_ev = decifrar_xml(ev["xml_original"])
                    if xml_ev:
                        nome_ev = f"eventos/Evento_{chave}_{ev['tipo_evento']}_{ev['sequencia']}.xml"
                        zf.writestr(nome_ev, str(xml_ev).encode("utf-8"))

    if adicionados == 0:
        raise ValueError("Nenhuma das notas selecionadas possui XML original armazenado.")

    return buffer.getvalue()
