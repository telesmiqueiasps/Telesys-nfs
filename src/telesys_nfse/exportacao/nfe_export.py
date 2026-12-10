"""Exportação de NF-e (modelo 55) para planilha Excel (.xlsx) e pacote ZIP de XMLs originais."""

from __future__ import annotations

import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.seguranca.cofre_local import decifrar_xml


def sugerir_nome_excel_nfe(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysNFe_{cnpj_limpo}_{per}.xlsx"


def sugerir_nome_zip_nfe(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysNFe_XMLs_{cnpj_limpo}_{per}.zip"


def _fmt_data_br(iso: str | None) -> str:
    if not iso:
        return ""
    p = str(iso)[:10].split("-")
    if len(p) == 3:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return str(iso)


def gerar_excel_nfe_bytes(
    nota_ids: list[int],
    caminho_banco: Path | None = None,
) -> bytes:
    """Gera planilha .xlsx formatada das NF-e selecionadas com linha de totais (=SUM)."""
    if not nota_ids:
        raise ValueError("Nenhuma NF-e informada para exportação em Excel.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                numero, serie, data_emissao, situacao, tem_xml_completo, status_manifestacao,
                cnpj_emitente, nome_emitente, uf_emitente,
                cnpj_destinatario, nome_destinatario,
                valor_total, valor_icms, valor_ipi, valor_ibs, valor_cbs, chave_acesso
            FROM nfe_notas
            WHERE id IN ({placeholders})
            ORDER BY substr(COALESCE(data_emissao, ''), 1, 10) DESC,
                     CAST(COALESCE(numero, '0') AS INTEGER) DESC
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

    if not rows:
        raise ValueError("Nenhuma NF-e encontrada no banco para os IDs informados.")

    wb = Workbook()
    ws = wb.active
    ws.title = "NF-e"

    cabecalhos = [
        "Número",
        "Série",
        "Emissão",
        "Situação",
        "XML",
        "Manifestação",
        "CNPJ/CPF Emitente",
        "Emitente",
        "UF",
        "CNPJ/CPF Destinatário",
        "Destinatário",
        "Valor Total (R$)",
        "ICMS (R$)",
        "IPI (R$)",
        "IBS (R$)",
        "CBS (R$)",
        "Chave de Acesso",
    ]
    ws.append(cabecalhos)

    fill_cab = PatternFill(start_color="0A1A2F", end_color="0A1A2F", fill_type="solid")
    font_cab = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for col_idx in range(1, len(cabecalhos) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill_cab
        cell.font = font_cab
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22

    fmt_moeda = "#,##0.00"
    for r in rows:
        cnpj_em = formatar_cnpj(r["cnpj_emitente"]) if len(r["cnpj_emitente"] or "") == 14 else (r["cnpj_emitente"] or "")
        cnpj_de = (
            formatar_cnpj(r["cnpj_destinatario"])
            if len(r["cnpj_destinatario"] or "") == 14
            else (r["cnpj_destinatario"] or "")
        )
        ws.append(
            [
                r["numero"] or "",
                r["serie"] or "",
                _fmt_data_br(r["data_emissao"]),
                r["situacao"] or "AUTORIZADA",
                "Completo" if r["tem_xml_completo"] else "Só resumo",
                r["status_manifestacao"] or "NAO_MANIFESTADA",
                cnpj_em,
                r["nome_emitente"] or "",
                r["uf_emitente"] or "",
                cnpj_de,
                r["nome_destinatario"] or "",
                float(r["valor_total"] or 0.0),
                float(r["valor_icms"] or 0.0),
                float(r["valor_ipi"] or 0.0),
                float(r["valor_ibs"] or 0.0),
                float(r["valor_cbs"] or 0.0),
                r["chave_acesso"] or "",
            ]
        )

    ultima_linha = ws.max_row
    for row_idx in range(2, ultima_linha + 1):
        for col_idx in (12, 13, 14, 15, 16):
            ws.cell(row=row_idx, column=col_idx).number_format = fmt_moeda

    # Linha de totais com =SUM
    linha_tot = ultima_linha + 1
    ws.cell(row=linha_tot, column=1, value=f"Totais ({len(rows)} NF-e)").font = Font(bold=True)
    fill_tot = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    for col_idx in range(1, len(cabecalhos) + 1):
        c = ws.cell(row=linha_tot, column=col_idx)
        c.fill = fill_tot
        c.font = Font(bold=True)
    for col_idx in (12, 13, 14, 15, 16):
        letra = get_column_letter(col_idx)
        cell = ws.cell(row=linha_tot, column=col_idx, value=f"=SUM({letra}2:{letra}{ultima_linha})")
        cell.number_format = fmt_moeda

    larguras = [12, 8, 13, 13, 12, 18, 20, 34, 6, 20, 32, 16, 14, 13, 13, 13, 46]
    for i, larg in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(i)].width = larg
    ws.freeze_panes = "A2"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def gerar_zip_xmls_nfe_bytes(
    nota_ids: list[int],
    incluir_eventos: bool = True,
    caminho_banco: Path | None = None,
) -> tuple[bytes, int]:
    """Empacota os XMLs originais íntegros das NF-e selecionadas (e eventos) em um ZIP."""
    if not nota_ids:
        raise ValueError("Nenhuma NF-e informada para exportação de XMLs.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                n.id, n.ambiente, n.chave_acesso, n.numero, n.tem_xml_completo,
                dc.xml_original AS xml_completo,
                dr.xml_original AS xml_resumo
            FROM nfe_notas n
            LEFT JOIN documentos_dfe dc ON dc.id = n.completo_dfe_id
            LEFT JOIN documentos_dfe dr ON dr.id = n.resumo_dfe_id
            WHERE n.id IN ({placeholders})
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

        chaves_amb = [(r["ambiente"], r["chave_acesso"]) for r in rows]
        eventos_rows = []
        if incluir_eventos and chaves_amb:
            for amb, ch in chaves_amb:
                evs = conn.execute(
                    """
                    SELECT e.chave_acesso, e.tp_evento, e.sequencia, d.xml_original
                    FROM nfe_eventos e
                    LEFT JOIN documentos_dfe d ON d.id = e.documento_dfe_id
                    WHERE e.ambiente = ? AND e.chave_acesso = ? AND d.xml_original IS NOT NULL
                    """,
                    (amb, ch),
                ).fetchall()
                eventos_rows.extend(evs)

    buf = BytesIO()
    adicionados = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            xml = decifrar_xml(r["xml_completo"]) or decifrar_xml(r["xml_resumo"])
            if not xml:
                continue
            sufixo = "procNFe" if r["xml_completo"] else "resNFe"
            chave = r["chave_acesso"] or str(r["id"])
            zf.writestr(f"{chave}-{sufixo}.xml", xml.encode("utf-8"))
            adicionados += 1

        for idx, ev in enumerate(eventos_rows, start=1):
            xml_ev = decifrar_xml(ev["xml_original"])
            if xml_ev:
                zf.writestr(
                    f"eventos/{ev['chave_acesso']}_{ev['tp_evento']}_{ev['sequencia']}_{idx}.xml",
                    xml_ev.encode("utf-8"),
                )

    if adicionados == 0:
        raise ValueError("Nenhum XML encontrado para as NF-e selecionadas.")

    return buf.getvalue(), adicionados
