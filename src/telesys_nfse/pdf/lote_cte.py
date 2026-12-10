"""Geração de PDF único em lote de DACTEs (CT-e modelo 57) com bookmarks, capa opcional e progresso."""

from __future__ import annotations

import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from telesys_nfse.banco.conexao import obter_conexao
from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.pdf.dacte import desenhar_dacte_no_canvas
from telesys_nfse.pdf.danfe import RODAPE_SISTEMA, _fmt_data, _fmt_num
from telesys_nfse.seguranca.cofre_local import decifrar_xml

ORDENACOES_LOTE_CTE: dict[str, str] = {
    "data": "substr(COALESCE(c.data_emissao, ''), 1, 10) ASC, CAST(COALESCE(c.numero, '0') AS INTEGER) ASC",
    "emitente": "UPPER(COALESCE(c.nome_emitente, '')) ASC, CAST(COALESCE(c.numero, '0') AS INTEGER) ASC",
    "prestador": "UPPER(COALESCE(c.nome_emitente, '')) ASC, CAST(COALESCE(c.numero, '0') AS INTEGER) ASC",
    "numero": "CAST(COALESCE(c.numero, '0') AS INTEGER) ASC, c.id ASC",
}


@dataclass
class OpcoesLoteCTe:
    nota_ids: list[int]
    ordenar_por: str = "data"
    incluir_canceladas: bool = False
    incluir_capa: bool = True
    cnpj_nome_arquivo: str = ""
    periodo_nome_arquivo: str = ""  # AAAA-MM


@dataclass
class EstadoJobLoteCTe:
    job_id: str
    status: str = "PENDENTE"
    total_selecionadas: int = 0
    total_elegiveis: int = 0
    ignoradas_situacao: int = 0
    processadas: int = 0
    geradas: int = 0
    percentual: int = 0
    nome_arquivo: str = ""
    caminho_arquivo: str | None = None
    falhas: list[dict[str, Any]] = field(default_factory=list)
    mensagem: str = ""

    def para_dict_publico(self) -> dict[str, Any]:
        dados = asdict(self)
        dados.pop("caminho_arquivo", None)
        return dados


def sugerir_nome_arquivo_lote_cte(cnpj: str = "", periodo: str = "") -> str:
    """Retorna o nome sugerido no padrão TelesysCTe_<CNPJ>_<AAAA-MM>.pdf."""
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per_limpo = (periodo or "").strip()
    if len(per_limpo) != 7:
        per_limpo = datetime.now().strftime("%Y-%m")
    return f"TelesysCTe_{cnpj_limpo}_{per_limpo}.pdf"


def _carregar_ctes_para_lote(
    nota_ids: list[int],
    ordenar_por: str,
    caminho_banco: Path | None = None,
) -> list[dict[str, Any]]:
    if not nota_ids:
        return []
    ordem_sql = ORDENACOES_LOTE_CTE.get(ordenar_por, ORDENACOES_LOTE_CTE["data"])
    placeholders = ",".join("?" for _ in nota_ids)

    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                c.id, c.ambiente, c.chave_acesso, c.modelo, c.numero, c.serie, c.data_emissao,
                c.cnpj_emitente, c.nome_emitente, c.uf_inicio, c.uf_fim, c.papel_empresa,
                c.valor_prestacao, c.valor_receber, c.valor_icms, c.valor_ibs, c.valor_cbs,
                c.situacao, d.xml_original
            FROM cte_notas c
            LEFT JOIN documentos_dfe d ON d.id = c.documento_dfe_id
            WHERE c.id IN ({placeholders})
            ORDER BY {ordem_sql}
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

        notas: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["xml_original"] = decifrar_xml(item.get("xml_original"))
            evs = conn.execute(
                """
                SELECT tp_evento, sequencia, data_evento, descricao, justificativa, protocolo
                FROM cte_eventos
                WHERE ambiente = ? AND chave_acesso = ?
                ORDER BY id ASC
                """,
                (item["ambiente"], item["chave_acesso"]),
            ).fetchall()
            item["eventos"] = [dict(e) for e in evs]
            notas.append(item)
    return notas


def _desenhar_capa_resumo_cte(
    c: Canvas,
    notas_validas: list[dict[str, Any]],
    *,
    cnpj_cabecalho: str,
    periodo_cabecalho: str,
) -> None:
    largura, altura = A4
    margem = 14 * mm
    x0 = margem
    x1 = largura - margem
    w = x1 - x0

    tot_prest = sum(float(n.get("valor_prestacao") or 0) for n in notas_validas)
    tot_rec = sum(float(n.get("valor_receber") or 0) for n in notas_validas)
    tot_icms = sum(float(n.get("valor_icms") or 0) for n in notas_validas)
    tot_ibs_cbs = sum(float(n.get("valor_ibs") or 0) + float(n.get("valor_cbs") or 0) for n in notas_validas)

    c.bookmarkPage("capa_resumo_cte")
    c.addOutlineEntry("Resumo do Lote CT-e", "capa_resumo_cte", level=0)

    def desenhar_cab(pagina_capa: int) -> float:
        y_top = altura - margem
        c.setFillColor(colors.HexColor("#0a1a2f"))
        c.roundRect(x0, y_top - 48, w, 48, 6, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(x0 + 14, y_top - 22, "Telesys — Relatório de Lote DACTE (CT-e)")
        c.setFont("Helvetica", 8.8)
        cnpj_fmt = (
            formatar_cnpj(cnpj_cabecalho)
            if len(normalizar_cnpj(cnpj_cabecalho)) == 14
            else (cnpj_cabecalho or "-")
        )
        c.drawString(
            x0 + 14,
            y_top - 38,
            f"CNPJ: {cnpj_fmt}   |   Período: {periodo_cabecalho or 'Personalizado'}   |   "
            f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}   |   Página {pagina_capa}",
        )
        y = y_top - 60

        if pagina_capa == 1:
            cartoes = [
                ("CT-e no Lote", str(len(notas_validas))),
                ("Prestações", f"R$ {_fmt_num(tot_prest)}"),
                ("Valor a Receber", f"R$ {_fmt_num(tot_rec)}"),
                ("Total ICMS", f"R$ {_fmt_num(tot_icms)}"),
                ("IBS + CBS", f"R$ {_fmt_num(tot_ibs_cbs)}"),
            ]
            w_card = (w - 4 * 6) / 5
            for idx, (titulo, val) in enumerate(cartoes):
                cx = x0 + idx * (w_card + 6)
                c.setFillColor(colors.HexColor("#f1f5f9"))
                c.setStrokeColor(colors.HexColor("#cbd5e1"))
                c.setLineWidth(0.6)
                c.roundRect(cx, y - 38, w_card, 38, 4, stroke=1, fill=1)
                c.setFillColor(colors.HexColor("#475569"))
                c.setFont("Helvetica", 7)
                c.drawString(cx + 6, y - 13, titulo)
                c.setFillColor(colors.HexColor("#0f172a"))
                c.setFont("Helvetica-Bold", 9.0)
                c.drawString(cx + 6, y - 29, val)
            y -= 48

        c.setFillColor(colors.HexColor("#e2e8f0"))
        c.rect(x0, y - 16, w, 16, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(x0 + 4, y - 11, "Emissão")
        c.drawString(x0 + 54, y - 11, "Número")
        c.drawString(x0 + 104, y - 11, "Transportadora")
        c.drawString(x0 + 314, y - 11, "Rota")
        c.drawString(x0 + 356, y - 11, "Papel")
        c.drawRightString(x0 + 448, y - 11, "ICMS")
        c.drawRightString(x1 - 4, y - 11, "A Receber")
        return y - 18

    def desenhar_rodape() -> None:
        c.setFillColor(colors.HexColor("#64748b"))
        c.setFont("Helvetica", 6.2)
        c.drawRightString(x1, 8 * mm, RODAPE_SISTEMA)

    pagina = 1
    y = desenhar_cab(pagina)
    h_linha = 13.5

    for idx, n in enumerate(notas_validas):
        if y - h_linha < 18 * mm:
            desenhar_rodape()
            c.showPage()
            pagina += 1
            y = desenhar_cab(pagina)

        if idx % 2 == 1:
            c.setFillColor(colors.HexColor("#f8fafc"))
            c.rect(x0, y - h_linha, w, h_linha, stroke=0, fill=1)

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica", 7.0)
        c.drawString(x0 + 4, y - 9.5, _fmt_data(n.get("data_emissao") or ""))
        c.drawString(x0 + 54, y - 9.5, str(n.get("numero") or "-")[:10])
        c.drawString(x0 + 104, y - 9.5, (n.get("nome_emitente") or "-")[:42])
        rota = f"{n.get('uf_inicio') or '?'}-{n.get('uf_fim') or '?'}"
        c.drawString(x0 + 314, y - 9.5, rota)
        c.drawString(x0 + 356, y - 9.5, str(n.get("papel_empresa") or "-")[:12])
        c.drawRightString(x0 + 448, y - 9.5, _fmt_num(float(n.get("valor_icms") or 0)))
        c.setFont("Helvetica-Bold", 7.0)
        c.drawRightString(x1 - 4, y - 9.5, _fmt_num(float(n.get("valor_receber") or 0)))

        c.setStrokeColor(colors.HexColor("#e2e8f0"))
        c.setLineWidth(0.35)
        c.line(x0, y - h_linha, x1, y - h_linha)
        y -= h_linha

    desenhar_rodape()
    c.showPage()


def gerar_pdf_lote_cte_arquivo(
    opcoes: OpcoesLoteCTe,
    caminho_saida: Path,
    caminho_banco: Path | None = None,
    ao_progredir: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Gera um único PDF contendo todos os DACTEs elegíveis do lote."""
    notas_brutas = _carregar_ctes_para_lote(opcoes.nota_ids, opcoes.ordenar_por, caminho_banco)
    total_sel = len(notas_brutas)

    elegiveis: list[dict[str, Any]] = []
    falhas: list[dict[str, Any]] = []
    ignoradas_situacao = 0

    for n in notas_brutas:
        sit = (n.get("situacao") or "AUTORIZADA").upper()
        if sit == "CANCELADA" and not opcoes.incluir_canceladas:
            ignoradas_situacao += 1
            continue
        if (n.get("modelo") or "57") != "57":
            falhas.append(
                {
                    "nota_id": n["id"],
                    "numero": n.get("numero") or "-",
                    "chave_acesso": n.get("chave_acesso") or "",
                    "emitente": n.get("nome_emitente") or "-",
                    "erro": f"Modelo {n.get('modelo')} (CT-e OS/GTV-e) não gera DACTE modelo 57.",
                }
            )
            continue
        if not (n.get("xml_original") or "").strip():
            falhas.append(
                {
                    "nota_id": n["id"],
                    "numero": n.get("numero") or "-",
                    "chave_acesso": n.get("chave_acesso") or "",
                    "emitente": n.get("nome_emitente") or "-",
                    "erro": "XML original ausente no banco.",
                }
            )
            continue
        elegiveis.append(n)

    if not elegiveis:
        raise ValueError(
            f"Nenhum CT-e modelo 57 elegível para gerar DACTE "
            f"({ignoradas_situacao} cancelado(s) excluído(s), {len(falhas)} ignorado(s))."
        )

    caminho_saida.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(caminho_saida), pagesize=A4)
    c.setTitle(f"Lote DACTE CT-e — {opcoes.periodo_nome_arquivo or 'Telesys'}")
    c.setAuthor(RODAPE_SISTEMA)

    if opcoes.incluir_capa:
        _desenhar_capa_resumo_cte(
            c,
            elegiveis,
            cnpj_cabecalho=opcoes.cnpj_nome_arquivo,
            periodo_cabecalho=opcoes.periodo_nome_arquivo,
        )

    geradas = 0
    total_el = len(elegiveis)
    for idx, n in enumerate(elegiveis, start=1):
        try:
            if geradas > 0:
                c.showPage()
            num = n.get("numero") or str(n["id"])
            emit = (n.get("nome_emitente") or "-")[:36]
            val = _fmt_num(float(n.get("valor_receber") or 0))
            desenhar_dacte_no_canvas(
                c,
                n["xml_original"],
                situacao=n.get("situacao", "AUTORIZADA"),
                eventos=n.get("eventos") or [],
                bookmark_titulo=f"CT-e {num} — {emit} (R$ {val})",
                bookmark_chave=f"cte_{n['id']}",
            )
            geradas += 1
        except Exception as exc:
            falhas.append(
                {
                    "nota_id": n["id"],
                    "numero": n.get("numero") or "-",
                    "chave_acesso": n.get("chave_acesso") or "",
                    "emitente": n.get("nome_emitente") or "-",
                    "erro": str(exc),
                }
            )

        if ao_progredir:
            ao_progredir(
                {
                    "total_selecionadas": total_sel,
                    "total_elegiveis": total_el,
                    "ignoradas_situacao": ignoradas_situacao,
                    "processadas": idx,
                    "geradas": geradas,
                    "percentual": int((idx / total_el) * 100),
                    "falhas": falhas,
                }
            )

    if geradas == 0:
        raise ValueError("Nenhum CT-e pôde ser renderizado no lote.")

    c.showPage()
    c.save()

    return {
        "total_selecionadas": total_sel,
        "total_elegiveis": total_el,
        "ignoradas_situacao": ignoradas_situacao,
        "processadas": total_el,
        "geradas": geradas,
        "percentual": 100,
        "falhas": falhas,
    }


class GerenciadorPdfLoteCTe:
    """Gerencia geração assíncrona em thread de lotes de DACTE sem travar a interface."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, EstadoJobLoteCTe] = {}

    def iniciar_job(self, opcoes: OpcoesLoteCTe, caminho_banco: Path) -> EstadoJobLoteCTe:
        job_id = uuid.uuid4().hex[:12]
        nome_arq = sugerir_nome_arquivo_lote_cte(opcoes.cnpj_nome_arquivo, opcoes.periodo_nome_arquivo)
        estado = EstadoJobLoteCTe(
            job_id=job_id,
            status="PROCESSANDO",
            total_selecionadas=len(opcoes.nota_ids),
            nome_arquivo=nome_arq,
            mensagem="Preparando geração do lote de DACTEs...",
        )
        with self._lock:
            self._jobs[job_id] = estado

        t = threading.Thread(
            target=self._executar_job,
            args=(job_id, opcoes, caminho_banco),
            daemon=True,
        )
        t.start()
        return estado

    def _executar_job(self, job_id: str, opcoes: OpcoesLoteCTe, caminho_banco: Path) -> None:
        tmp_dir = Path(tempfile.gettempdir()) / "telesys_cte_lotes"
        caminho_pdf = tmp_dir / f"{job_id}.pdf"

        def on_prog(info: dict[str, Any]) -> None:
            with self._lock:
                st = self._jobs.get(job_id)
                if st:
                    st.total_selecionadas = info["total_selecionadas"]
                    st.total_elegiveis = info["total_elegiveis"]
                    st.ignoradas_situacao = info["ignoradas_situacao"]
                    st.processadas = info["processadas"]
                    st.geradas = info["geradas"]
                    st.percentual = info["percentual"]
                    st.falhas = list(info["falhas"])
                    st.mensagem = f"Gerando DACTE {info['processadas']} de {info['total_elegiveis']}..."

        try:
            res = gerar_pdf_lote_cte_arquivo(opcoes, caminho_pdf, caminho_banco, ao_progredir=on_prog)
            with self._lock:
                st = self._jobs[job_id]
                st.status = "CONCLUIDO"
                st.total_selecionadas = res["total_selecionadas"]
                st.total_elegiveis = res["total_elegiveis"]
                st.ignoradas_situacao = res["ignoradas_situacao"]
                st.processadas = res["processadas"]
                st.geradas = res["geradas"]
                st.percentual = 100
                st.falhas = list(res["falhas"])
                st.caminho_arquivo = str(caminho_pdf)
                msg = f"Lote concluído: {res['geradas']} DACTE(s) em um único PDF."
                if res["falhas"]:
                    msg += f" Pendências: {len(res['falhas'])}."
                st.mensagem = msg
        except Exception as exc:
            with self._lock:
                st = self._jobs[job_id]
                st.status = "ERRO"
                st.mensagem = str(exc)

    def obter_job(self, job_id: str) -> EstadoJobLoteCTe | None:
        with self._lock:
            return self._jobs.get(job_id)
