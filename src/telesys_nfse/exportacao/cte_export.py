"""Exportação de CT-e (modelo 57) para planilha Excel (.xlsx) e pacote ZIP de XMLs originais."""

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
from telesys_nfse.cte.parser_cte import MAPA_MODAL_CTE, MAPA_TP_CTE
from telesys_nfse.seguranca.cofre_local import decifrar_xml


def sugerir_nome_excel_cte(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysCTe_{cnpj_limpo}_{per}.xlsx"


def sugerir_nome_zip_cte(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysCTe_XMLs_{cnpj_limpo}_{per}.zip"


def _fmt_data_br(iso: str | None) -> str:
    if not iso:
        return ""
    p = str(iso)[:10].split("-")
    if len(p) == 3:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return str(iso)


def gerar_excel_cte_bytes(
    nota_ids: list[int],
    caminho_banco: Path | None = None,
) -> bytes:
    """Gera planilha .xlsx formatada dos CT-e selecionados com linha de totais (=SUM)."""
    if not nota_ids:
        raise ValueError("Nenhum CT-e informado para exportação em Excel.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                numero, serie, modelo, tp_cte, modal, data_emissao, situacao, papel_empresa,
                cnpj_emitente, nome_emitente, uf_inicio, mun_inicio, uf_fim, mun_fim,
                valor_prestacao, valor_receber, valor_icms, valor_ibs, valor_cbs, chave_acesso
            FROM cte_notas
            WHERE id IN ({placeholders})
            ORDER BY substr(COALESCE(data_emissao, ''), 1, 10) DESC,
                     CAST(COALESCE(numero, '0') AS INTEGER) DESC
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

    if not rows:
        raise ValueError("Nenhum CT-e encontrado no banco para os IDs informados.")

    wb = Workbook()
    ws = wb.active
    ws.title = "CT-e"

    cabecalhos = [
        "Número",
        "Série",
        "Mod.",
        "Tipo CT-e",
        "Modal",
        "Emissão",
        "Situação",
        "Papel Empresa",
        "CNPJ Transportadora",
        "Transportadora",
        "Origem",
        "Destino",
        "Prestação (R$)",
        "A Receber (R$)",
        "ICMS (R$)",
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
        orig = f"{r['mun_inicio'] or ''} - {r['uf_inicio'] or ''}".strip(" -")
        dest = f"{r['mun_fim'] or ''} - {r['uf_fim'] or ''}".strip(" -")
        ws.append(
            [
                r["numero"] or "",
                r["serie"] or "",
                r["modelo"] or "57",
                MAPA_TP_CTE.get(str(r["tp_cte"] or "0"), str(r["tp_cte"] or "0")),
                MAPA_MODAL_CTE.get(str(r["modal"] or "01"), str(r["modal"] or "01")),
                _fmt_data_br(r["data_emissao"]),
                r["situacao"] or "AUTORIZADA",
                r["papel_empresa"] or "OUTRO",
                cnpj_em,
                r["nome_emitente"] or "",
                orig,
                dest,
                float(r["valor_prestacao"] or 0.0),
                float(r["valor_receber"] or 0.0),
                float(r["valor_icms"] or 0.0),
                float(r["valor_ibs"] or 0.0),
                float(r["valor_cbs"] or 0.0),
                r["chave_acesso"] or "",
            ]
        )

    ultima_linha = ws.max_row
    for row_idx in range(2, ultima_linha + 1):
        for col_idx in (13, 14, 15, 16, 17):
            ws.cell(row=row_idx, column=col_idx).number_format = fmt_moeda

    linha_tot = ultima_linha + 1
    ws.cell(row=linha_tot, column=1, value=f"Totais ({len(rows)} CT-e)").font = Font(bold=True)
    fill_tot = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    for col_idx in range(1, len(cabecalhos) + 1):
        c = ws.cell(row=linha_tot, column=col_idx)
        c.fill = fill_tot
        c.font = Font(bold=True)
    for col_idx in (13, 14, 15, 16, 17):
        letra = get_column_letter(col_idx)
        cell = ws.cell(row=linha_tot, column=col_idx, value=f"=SUM({letra}2:{letra}{ultima_linha})")
        cell.number_format = fmt_moeda

    larguras = [12, 8, 7, 14, 13, 13, 13, 15, 20, 34, 22, 22, 15, 15, 13, 12, 12, 46]
    for i, larg in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(i)].width = larg
    ws.freeze_panes = "A2"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def gerar_zip_xmls_cte_bytes(
    nota_ids: list[int],
    incluir_eventos: bool = True,
    caminho_banco: Path | None = None,
) -> tuple[bytes, int]:
    """Empacota os XMLs originais íntegros dos CT-e selecionados (e eventos) em um ZIP."""
    if not nota_ids:
        raise ValueError("Nenhum CT-e informado para exportação de XMLs.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT c.id, c.ambiente, c.chave_acesso, d.xml_original
            FROM cte_notas c
            LEFT JOIN documentos_dfe d ON d.id = c.documento_dfe_id
            WHERE c.id IN ({placeholders})
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

        eventos_rows = []
        if incluir_eventos:
            for r in rows:
                evs = conn.execute(
                    """
                    SELECT e.chave_acesso, e.tp_evento, e.sequencia, d.xml_original
                    FROM cte_eventos e
                    LEFT JOIN documentos_dfe d ON d.id = e.documento_dfe_id
                    WHERE e.ambiente = ? AND e.chave_acesso = ? AND d.xml_original IS NOT NULL
                    """,
                    (r["ambiente"], r["chave_acesso"]),
                ).fetchall()
                eventos_rows.extend(evs)

    buf = BytesIO()
    adicionados = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            xml = decifrar_xml(r["xml_original"])
            if not xml:
                continue
            chave = r["chave_acesso"] or str(r["id"])
            zf.writestr(f"{chave}-procCTe.xml", xml.encode("utf-8"))
            adicionados += 1

        for idx, ev in enumerate(eventos_rows, start=1):
            xml_ev = decifrar_xml(ev["xml_original"])
            if xml_ev:
                zf.writestr(
                    f"eventos/{ev['chave_acesso']}_{ev['tp_evento']}_{ev['sequencia']}_{idx}.xml",
                    xml_ev.encode("utf-8"),
                )

    if adicionados == 0:
        raise ValueError("Nenhum XML encontrado para os CT-e selecionados.")

    return buf.getvalue(), adicionados
