"""Exportação de notas fiscais para planilha Excel (.xlsx) com totalizadores."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj


def sugerir_nome_excel(cnpj: str = "", periodo: str = "") -> str:
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per = periodo.strip() if len((periodo or "").strip()) == 7 else datetime.now().strftime("%Y-%m")
    return f"TelesysNFSe_{cnpj_limpo}_{per}.xlsx"


def _fmt_data_br(iso: str | None) -> str:
    if not iso:
        return ""
    p = str(iso)[:10].split("-")
    if len(p) == 3:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return str(iso)


def gerar_excel_notas_bytes(
    nota_ids: list[int],
    caminho_banco: Path | None = None,
) -> bytes:
    """Gera uma planilha .xlsx formatada com as notas selecionadas e linha de totais."""
    if not nota_ids:
        raise ValueError("Nenhuma nota informada para exportação em Excel.")

    placeholders = ",".join("?" for _ in nota_ids)
    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                numero, serie, competencia, data_emissao, papel_empresa, situacao,
                cnpj_prestador, nome_prestador, cnpj_tomador, nome_tomador,
                municipio, uf, valor_servicos, valor_iss, iss_retido,
                valor_retencoes, valor_liquido, valor_ibs, valor_cbs, chave_acesso
            FROM notas_fiscais
            WHERE id IN ({placeholders})
            ORDER BY COALESCE(competencia, substr(data_emissao, 1, 10)) DESC,
                     CAST(COALESCE(numero, '0') AS INTEGER) DESC
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

    if not rows:
        raise ValueError("Nenhuma nota encontrada no banco para os IDs informados.")

    wb = Workbook()
    ws = wb.active
    ws.title = "Notas Fiscais"

    cabecalhos = [
        "Número",
        "Série",
        "Competência",
        "Emissão",
        "Papel",
        "Situação",
        "CNPJ Prestador",
        "Prestador",
        "CNPJ Tomador",
        "Tomador",
        "Município",
        "UF",
        "Serviços (R$)",
        "ISS (R$)",
        "ISS Retido",
        "Retenções (R$)",
        "Líquido (R$)",
        "IBS (R$)",
        "CBS (R$)",
        "Chave de Acesso",
    ]
    ws.append(cabecalhos)

    estilo_cab_fill = PatternFill(start_color="0A1A2F", end_color="0A1A2F", fill_type="solid")
    estilo_cab_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_idx in range(1, len(cabecalhos) + 1):
        cel = ws.cell(row=1, column=col_idx)
        cel.fill = estilo_cab_fill
        cel.font = estilo_cab_font
        cel.alignment = Alignment(horizontal="center", vertical="center")

    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24

    formato_moeda = "#,##0.00"
    colunas_moeda = (13, 14, 16, 17, 18, 19)

    for r in rows:
        cnpj_p = str(r["cnpj_prestador"] or "")
        cnpj_t = str(r["cnpj_tomador"] or "")
        linha = [
            str(r["numero"] or ""),
            str(r["serie"] or ""),
            _fmt_data_br(r["competencia"]),
            _fmt_data_br(r["data_emissao"]),
            str(r["papel_empresa"] or ""),
            str(r["situacao"] or ""),
            formatar_cnpj(cnpj_p) if len(cnpj_p) == 14 else cnpj_p,
            str(r["nome_prestador"] or ""),
            formatar_cnpj(cnpj_t) if len(cnpj_t) == 14 else cnpj_t,
            str(r["nome_tomador"] or ""),
            str(r["municipio"] or ""),
            str(r["uf"] or ""),
            float(r["valor_servicos"] or 0),
            float(r["valor_iss"] or 0),
            "Sim" if r["iss_retido"] else "Não",
            float(r["valor_retencoes"] or 0),
            float(r["valor_liquido"] or 0),
            float(r["valor_ibs"] or 0),
            float(r["valor_cbs"] or 0),
            str(r["chave_acesso"] or ""),
        ]
        ws.append(linha)
        row_idx = ws.max_row
        for c_idx in colunas_moeda:
            ws.cell(row=row_idx, column=c_idx).number_format = formato_moeda

    # Linha de totais
    ultima_dados = ws.max_row
    linha_total = ultima_dados + 1
    ws.cell(row=linha_total, column=1, value="Totais").font = Font(bold=True)
    ws.cell(row=linha_total, column=2, value=f"{len(rows)} nota(s)").font = Font(bold=True)

    fill_total = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
    for c_idx in range(1, len(cabecalhos) + 1):
        cel = ws.cell(row=linha_total, column=c_idx)
        cel.fill = fill_total
        cel.font = Font(bold=True)

    for c_idx in colunas_moeda:
        letra = get_column_letter(c_idx)
        cel = ws.cell(row=linha_total, column=c_idx, value=f"=SUM({letra}2:{letra}{ultima_dados})")
        cel.number_format = formato_moeda
        cel.font = Font(bold=True)

    # Ajuste automático de largura das colunas
    larguras = {
        1: 12, 2: 8, 3: 13, 4: 13, 5: 14, 6: 13,
        7: 20, 8: 34, 9: 20, 10: 30, 11: 20, 12: 6,
        13: 15, 14: 13, 15: 11, 16: 15, 17: 15, 18: 13, 19: 13, 20: 54,
    }
    for c_idx, largura in larguras.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = largura

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
