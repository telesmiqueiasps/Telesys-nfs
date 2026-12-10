"""Geração de PDF único em lote de DANFEs (NF-e modelo 55) com bookmarks, capa opcional e progresso."""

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
from telesys_nfse.pdf.danfe import RODAPE_SISTEMA, _fmt_data, _fmt_num, desenhar_danfe_no_canvas
from telesys_nfse.seguranca.cofre_local import decifrar_xml

ORDENACOES_LOTE_NFE: dict[str, str] = {
    "data": "substr(COALESCE(n.data_emissao, ''), 1, 10) ASC, CAST(COALESCE(n.numero, '0') AS INTEGER) ASC",
    "emitente": "UPPER(COALESCE(n.nome_emitente, '')) ASC, CAST(COALESCE(n.numero, '0') AS INTEGER) ASC",
    "prestador": "UPPER(COALESCE(n.nome_emitente, '')) ASC, CAST(COALESCE(n.numero, '0') AS INTEGER) ASC",
    "numero": "CAST(COALESCE(n.numero, '0') AS INTEGER) ASC, n.id ASC",
}


@dataclass
class OpcoesLoteNFe:
    nota_ids: list[int]
    ordenar_por: str = "data"  # data | emitente | numero
    incluir_canceladas: bool = False
    incluir_capa: bool = True
    cnpj_nome_arquivo: str = ""
    periodo_nome_arquivo: str = ""  # AAAA-MM


@dataclass
class EstadoJobLoteNFe:
    job_id: str
    status: str = "PENDENTE"  # PENDENTE | PROCESSANDO | CONCLUIDO | ERRO
    total_selecionadas: int = 0
    total_elegiveis: int = 0
    ignoradas_situacao: int = 0
    ignoradas_resumo: int = 0
    processadas: int = 0
    geradas: int = 0
    percentual: int = 0
    nome_arquivo: str = ""
    caminho_arquivo: str | None = None
    falhas: list[dict[str, Any]] = field(default_factory=list)
    sem_xml_completo: list[dict[str, Any]] = field(default_factory=list)
    mensagem: str = ""

    def para_dict_publico(self) -> dict[str, Any]:
        dados = asdict(self)
        dados.pop("caminho_arquivo", None)
        return dados


def sugerir_nome_arquivo_lote_nfe(cnpj: str = "", periodo: str = "") -> str:
    """Retorna o nome sugerido no padrão TelesysNFe_<CNPJ>_<AAAA-MM>.pdf."""
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per_limpo = (periodo or "").strip()
    if len(per_limpo) != 7:
        per_limpo = datetime.now().strftime("%Y-%m")
    return f"TelesysNFe_{cnpj_limpo}_{per_limpo}.pdf"


def _carregar_nfes_para_lote(
    nota_ids: list[int],
    ordenar_por: str,
    caminho_banco: Path | None = None,
) -> list[dict[str, Any]]:
    if not nota_ids:
        return []
    ordem_sql = ORDENACOES_LOTE_NFE.get(ordenar_por, ORDENACOES_LOTE_NFE["data"])
    placeholders = ",".join("?" for _ in nota_ids)

    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                n.id, n.ambiente, n.chave_acesso, n.numero, n.serie, n.data_emissao,
                n.cnpj_emitente, n.nome_emitente, n.uf_emitente,
                n.valor_total, n.valor_icms, n.valor_ipi, n.valor_ibs, n.valor_cbs,
                n.situacao, n.tem_xml_completo,
                dc.xml_original AS xml_completo
            FROM nfe_notas n
            LEFT JOIN documentos_dfe dc ON dc.id = n.completo_dfe_id
            WHERE n.id IN ({placeholders})
            ORDER BY {ordem_sql}
            """,
            [int(i) for i in nota_ids],
        ).fetchall()

        notas: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["xml_completo"] = decifrar_xml(item.get("xml_completo"))
            evs = conn.execute(
                """
                SELECT tp_evento, sequencia, data_evento, descricao, justificativa, protocolo
                FROM nfe_eventos
                WHERE ambiente = ? AND chave_acesso = ?
                ORDER BY id ASC
                """,
                (item["ambiente"], item["chave_acesso"]),
            ).fetchall()
            item["eventos"] = [dict(e) for e in evs]
            notas.append(item)
    return notas


def _desenhar_capa_resumo_nfe(
    c: Canvas,
    notas_validas: list[dict[str, Any]],
    sem_xml: list[dict[str, Any]],
    *,
    cnpj_cabecalho: str,
    periodo_cabecalho: str,
) -> None:
    """Desenha capa/resumo paginada com totais e relação das NF-e incluídas no lote."""
    largura, altura = A4
    margem = 14 * mm
    x0 = margem
    x1 = largura - margem
    w = x1 - x0

    total_valor = sum(float(n.get("valor_total") or 0) for n in notas_validas)
    total_icms = sum(float(n.get("valor_icms") or 0) for n in notas_validas)
    total_ipi = sum(float(n.get("valor_ipi") or 0) for n in notas_validas)
    total_ibs_cbs = sum(float(n.get("valor_ibs") or 0) + float(n.get("valor_cbs") or 0) for n in notas_validas)

    c.bookmarkPage("capa_resumo_nfe")
    c.addOutlineEntry("Resumo do Lote NF-e", "capa_resumo_nfe", level=0)

    def desenhar_cabecalho_capa(pagina_capa: int) -> float:
        y_top = altura - margem
        c.setFillColor(colors.HexColor("#0a1a2f"))
        c.roundRect(x0, y_top - 48, w, 48, 6, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(x0 + 14, y_top - 22, "Telesys — Relatório de Lote DANFE (NF-e)")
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
                ("NF-e no Lote", str(len(notas_validas))),
                ("Valor Total", f"R$ {_fmt_num(total_valor)}"),
                ("Total ICMS", f"R$ {_fmt_num(total_icms)}"),
                ("Total IPI", f"R$ {_fmt_num(total_ipi)}"),
                ("IBS + CBS", f"R$ {_fmt_num(total_ibs_cbs)}"),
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
                c.setFont("Helvetica-Bold", 9.2)
                c.drawString(cx + 6, y - 29, val)
            y -= 48

            if sem_xml:
                c.setFillColor(colors.HexColor("#fffbeb"))
                c.setStrokeColor(colors.HexColor("#f59e0b"))
                c.setLineWidth(0.6)
                c.roundRect(x0, y - 22, w, 22, 4, stroke=1, fill=1)
                c.setFillColor(colors.HexColor("#92400e"))
                c.setFont("Helvetica-Bold", 7.5)
                c.drawString(
                    x0 + 8,
                    y - 14,
                    f"Aviso: {len(sem_xml)} NF-e(s) selecionada(s) possuem apenas resumo (sem XML completo) e não foram incluídas neste PDF.",
                )
                y -= 28

        # Cabeçalho da tabela
        c.setFillColor(colors.HexColor("#e2e8f0"))
        c.rect(x0, y - 16, w, 16, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(x0 + 4, y - 11, "Emissão")
        c.drawString(x0 + 54, y - 11, "Número")
        c.drawString(x0 + 106, y - 11, "Emitente")
        c.drawString(x0 + 324, y - 11, "UF")
        c.drawString(x0 + 346, y - 11, "Situação")
        c.drawRightString(x0 + 448, y - 11, "ICMS")
        c.drawRightString(x1 - 4, y - 11, "Valor Total")
        return y - 18

    def desenhar_rodape() -> None:
        c.setFillColor(colors.HexColor("#64748b"))
        c.setFont("Helvetica", 6.2)
        c.drawRightString(x1, 8 * mm, RODAPE_SISTEMA)

    pagina = 1
    y = desenhar_cabecalho_capa(pagina)
    h_linha = 13.5

    for idx, n in enumerate(notas_validas):
        if y - h_linha < 18 * mm:
            desenhar_rodape()
            c.showPage()
            pagina += 1
            y = desenhar_cabecalho_capa(pagina)

        if idx % 2 == 1:
            c.setFillColor(colors.HexColor("#f8fafc"))
            c.rect(x0, y - h_linha, w, h_linha, stroke=0, fill=1)

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica", 7.0)
        c.drawString(x0 + 4, y - 9.5, _fmt_data(n.get("data_emissao") or ""))
        c.drawString(x0 + 54, y - 9.5, str(n.get("numero") or "-")[:10])
        nome_em = (n.get("nome_emitente") or "-")[:44]
        c.drawString(x0 + 106, y - 9.5, nome_em)
        c.drawString(x0 + 324, y - 9.5, str(n.get("uf_emitente") or "-"))
        c.drawString(x0 + 346, y - 9.5, str(n.get("situacao") or "AUTORIZADA")[:12])
        c.drawRightString(x0 + 448, y - 9.5, _fmt_num(float(n.get("valor_icms") or 0)))
        c.setFont("Helvetica-Bold", 7.0)
        c.drawRightString(x1 - 4, y - 9.5, _fmt_num(float(n.get("valor_total") or 0)))

        c.setStrokeColor(colors.HexColor("#e2e8f0"))
        c.setLineWidth(0.35)
        c.line(x0, y - h_linha, x1, y - h_linha)
        y -= h_linha

    desenhar_rodape()
    c.showPage()


def gerar_pdf_lote_nfe_arquivo(
    opcoes: OpcoesLoteNFe,
    caminho_saida: Path,
    caminho_banco: Path | None = None,
    ao_progredir: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Gera um único PDF contendo todos os DANFEs elegíveis do lote."""
    notas_brutas = _carregar_nfes_para_lote(opcoes.nota_ids, opcoes.ordenar_por, caminho_banco)
    total_sel = len(notas_brutas)

    elegiveis: list[dict[str, Any]] = []
    sem_xml: list[dict[str, Any]] = []
    ignoradas_situacao = 0

    for n in notas_brutas:
        sit = (n.get("situacao") or "AUTORIZADA").upper()
        if sit == "CANCELADA" and not opcoes.incluir_canceladas:
            ignoradas_situacao += 1
            continue
        if not n.get("tem_xml_completo") or not (n.get("xml_completo") or "").strip():
            sem_xml.append(
                {
                    "nota_id": n["id"],
                    "numero": n.get("numero") or "-",
                    "chave_acesso": n.get("chave_acesso") or "",
                    "emitente": n.get("nome_emitente") or "-",
                }
            )
            continue
        elegiveis.append(n)

    if not elegiveis:
        motivo = (
            f"Nenhuma NF-e elegível com XML completo para gerar DANFE "
            f"({len(sem_xml)} somente resumo, {ignoradas_situacao} cancelada(s) excluída(s))."
        )
        raise ValueError(motivo)

    caminho_saida.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(caminho_saida), pagesize=A4)
    c.setTitle(f"Lote DANFE NF-e — {opcoes.periodo_nome_arquivo or 'Telesys'}")
    c.setAuthor(RODAPE_SISTEMA)

    if opcoes.incluir_capa:
        _desenhar_capa_resumo_nfe(
            c,
            elegiveis,
            sem_xml,
            cnpj_cabecalho=opcoes.cnpj_nome_arquivo,
            periodo_cabecalho=opcoes.periodo_nome_arquivo,
        )

    falhas: list[dict[str, Any]] = []
    geradas = 0
    total_el = len(elegiveis)

    for idx, n in enumerate(elegiveis, start=1):
        try:
            if geradas > 0:
                c.showPage()
            num = n.get("numero") or str(n["id"])
            emit = (n.get("nome_emitente") or "-")[:36]
            val = _fmt_num(float(n.get("valor_total") or 0))
            desenhar_danfe_no_canvas(
                c,
                n["xml_completo"],
                situacao=n.get("situacao", "AUTORIZADA"),
                eventos=n.get("eventos") or [],
                bookmark_titulo=f"NF-e {num} — {emit} (R$ {val})",
                bookmark_chave=f"nfe_{n['id']}",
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
                    "ignoradas_resumo": len(sem_xml),
                    "processadas": idx,
                    "geradas": geradas,
                    "percentual": int((idx / total_el) * 100),
                    "falhas": falhas,
                    "sem_xml_completo": sem_xml,
                }
            )

    if geradas == 0:
        raise ValueError("Nenhuma NF-e pôde ser renderizada no lote. Verifique as falhas informadas.")

    c.showPage()
    c.save()

    return {
        "total_selecionadas": total_sel,
        "total_elegiveis": total_el,
        "ignoradas_situacao": ignoradas_situacao,
        "ignoradas_resumo": len(sem_xml),
        "processadas": total_el,
        "geradas": geradas,
        "percentual": 100,
        "falhas": falhas,
        "sem_xml_completo": sem_xml,
    }


class GerenciadorPdfLoteNFe:
    """Gerencia geração assíncrona em thread de lotes de DANFE sem travar a interface."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, EstadoJobLoteNFe] = {}

    def iniciar_job(self, opcoes: OpcoesLoteNFe, caminho_banco: Path) -> EstadoJobLoteNFe:
        job_id = uuid.uuid4().hex[:12]
        nome_arq = sugerir_nome_arquivo_lote_nfe(opcoes.cnpj_nome_arquivo, opcoes.periodo_nome_arquivo)
        estado = EstadoJobLoteNFe(
            job_id=job_id,
            status="PROCESSANDO",
            total_selecionadas=len(opcoes.nota_ids),
            nome_arquivo=nome_arq,
            mensagem="Preparando geração do lote de DANFEs...",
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

    def _executar_job(self, job_id: str, opcoes: OpcoesLoteNFe, caminho_banco: Path) -> None:
        tmp_dir = Path(tempfile.gettempdir()) / "telesys_nfe_lotes"
        caminho_pdf = tmp_dir / f"{job_id}.pdf"

        def on_prog(info: dict[str, Any]) -> None:
            with self._lock:
                st = self._jobs.get(job_id)
                if st:
                    st.total_selecionadas = info["total_selecionadas"]
                    st.total_elegiveis = info["total_elegiveis"]
                    st.ignoradas_situacao = info["ignoradas_situacao"]
                    st.ignoradas_resumo = info["ignoradas_resumo"]
                    st.processadas = info["processadas"]
                    st.geradas = info["geradas"]
                    st.percentual = info["percentual"]
                    st.falhas = list(info["falhas"])
                    st.sem_xml_completo = list(info["sem_xml_completo"])
                    st.mensagem = f"Gerando DANFE {info['processadas']} de {info['total_elegiveis']}..."

        try:
            res = gerar_pdf_lote_nfe_arquivo(opcoes, caminho_pdf, caminho_banco, ao_progredir=on_prog)
            with self._lock:
                st = self._jobs[job_id]
                st.status = "CONCLUIDO"
                st.total_selecionadas = res["total_selecionadas"]
                st.total_elegiveis = res["total_elegiveis"]
                st.ignoradas_situacao = res["ignoradas_situacao"]
                st.ignoradas_resumo = res["ignoradas_resumo"]
                st.processadas = res["processadas"]
                st.geradas = res["geradas"]
                st.percentual = 100
                st.falhas = list(res["falhas"])
                st.sem_xml_completo = list(res["sem_xml_completo"])
                st.caminho_arquivo = str(caminho_pdf)
                msg = f"Lote concluído: {res['geradas']} DANFE(s) em um único PDF."
                if res["ignoradas_resumo"]:
                    msg += f" Sem XML completo: {res['ignoradas_resumo']} nota(s)."
                if res["falhas"]:
                    msg += f" Falhas: {len(res['falhas'])}."
                st.mensagem = msg
        except Exception as exc:
            with self._lock:
                st = self._jobs[job_id]
                st.status = "ERRO"
                st.mensagem = str(exc)

    def obter_job(self, job_id: str) -> EstadoJobLoteNFe | None:
        with self._lock:
            return self._jobs.get(job_id)
