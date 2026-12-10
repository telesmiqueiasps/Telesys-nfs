"""Geração de PDF único em lote (DANFSe) com bookmarks, capa/resumo opcional e progresso."""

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
from telesys_nfse.config import CREDITO_DESENVOLVEDOR
from telesys_nfse.seguranca.cofre_local import decifrar_xml
from telesys_nfse.pdf.danfse import (
    _fmt_data,
    _fmt_moeda,
    desenhar_pagina_danfse,
    extrair_modelo_danfse,
)

ORDENACOES_LOTE: dict[str, str] = {
    "data": "COALESCE(n.competencia, substr(n.data_emissao, 1, 10)) ASC, CAST(COALESCE(n.numero, '0') AS INTEGER) ASC",
    "prestador": "UPPER(COALESCE(n.nome_prestador, '')) ASC, CAST(COALESCE(n.numero, '0') AS INTEGER) ASC",
    "numero": "CAST(COALESCE(n.numero, '0') AS INTEGER) ASC, n.id ASC",
}


@dataclass
class OpcoesLotePDF:
    nota_ids: list[int]
    ordenar_por: str = "data"  # data | prestador | numero
    incluir_canceladas: bool = False
    incluir_substituidas: bool = False
    incluir_capa: bool = True
    cnpj_nome_arquivo: str = ""
    periodo_nome_arquivo: str = ""  # AAAA-MM


@dataclass
class FalhaNotaLote:
    nota_id: int
    numero: str
    chave_acesso: str
    prestador: str
    erro: str


@dataclass
class EstadoJobLote:
    job_id: str
    status: str = "PENDENTE"  # PENDENTE | PROCESSANDO | CONCLUIDO | ERRO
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


def sugerir_nome_arquivo_lote(cnpj: str = "", periodo: str = "") -> str:
    """Retorna o nome sugerido no padrão TelesysNFSe_<CNPJ>_<AAAA-MM>.pdf."""
    cnpj_limpo = normalizar_cnpj(cnpj) or "EMPRESA"
    per_limpo = (periodo or "").strip()
    if len(per_limpo) != 7:
        per_limpo = datetime.now().strftime("%Y-%m")
    return f"TelesysNFSe_{cnpj_limpo}_{per_limpo}.pdf"


def _carregar_notas_para_lote(
    nota_ids: list[int],
    ordenar_por: str,
    caminho_banco: Path | None = None,
) -> list[dict[str, Any]]:
    if not nota_ids:
        return []
    ordem_sql = ORDENACOES_LOTE.get(ordenar_por, ORDENACOES_LOTE["data"])
    placeholders = ",".join("?" for _ in nota_ids)

    with obter_conexao(caminho_banco) as conn:
        rows = conn.execute(
            f"""
            SELECT
                n.id, n.ambiente, n.chave_acesso, n.numero, n.competencia, n.data_emissao,
                n.cnpj_prestador, n.nome_prestador, n.valor_servicos, n.valor_iss,
                n.valor_retencoes, n.valor_liquido, n.situacao, d.xml_original
            FROM notas_fiscais n
            LEFT JOIN documentos_dfe d ON d.id = n.documento_dfe_id
            WHERE n.id IN ({placeholders})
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
                SELECT tipo_evento, data_evento, descricao, protocolo
                FROM eventos_nota
                WHERE ambiente = ? AND chave_acesso = ?
                ORDER BY id ASC
                """,
                (item["ambiente"], item["chave_acesso"]),
            ).fetchall()
            item["eventos"] = [dict(e) for e in evs]
            notas.append(item)
    return notas


def _desenhar_capa_resumo(
    c: Canvas,
    notas_validas: list[dict[str, Any]],
    *,
    cnpj_cabecalho: str,
    periodo_cabecalho: str,
) -> None:
    """Desenha capa/resumo paginada com totais e lista de todas as notas incluídas no lote."""
    largura, altura = A4
    margem = 14 * mm
    x0 = margem
    x1 = largura - margem
    w = x1 - x0

    total_serv = sum(float(n.get("valor_servicos") or 0) for n in notas_validas)
    total_iss = sum(float(n.get("valor_iss") or 0) for n in notas_validas)
    total_ret = sum(float(n.get("valor_retencoes") or 0) for n in notas_validas)
    total_liq = sum(float(n.get("valor_liquido") or 0) for n in notas_validas)

    c.bookmarkPage("capa_resumo")
    c.addOutlineEntry("Resumo do Lote", "capa_resumo", level=0)

    def desenhar_cabecalho_capa(pagina_capa: int) -> float:
        y_top = altura - margem
        # Faixa azul Telesys NFSe
        c.setFillColor(colors.HexColor("#1d4ed8"))
        c.roundRect(x0, y_top - 48, w, 48, 6, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(x0 + 14, y_top - 22, "Telesys Notas — Relatório de Lote DANFSe")
        c.setFont("Helvetica", 9)
        cnpj_fmt = formatar_cnpj(cnpj_cabecalho) if len(normalizar_cnpj(cnpj_cabecalho)) == 14 else (cnpj_cabecalho or "-")
        c.drawString(
            x0 + 14,
            y_top - 38,
            f"Empresa: {cnpj_fmt}   |   Referência: {periodo_cabecalho or '-'}   |   Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        )

        y = y_top - 64
        if pagina_capa == 1:
            # Cartões de totais
            cards = [
                ("Qtd. Notas", str(len(notas_validas))),
                ("Serviços", _fmt_moeda(total_serv, False)),
                ("ISS", _fmt_moeda(total_iss, False)),
                ("Retenções", _fmt_moeda(total_ret, False)),
                ("Valor Líquido", _fmt_moeda(total_liq, False)),
            ]
            cw = (w - 4 * 6) / 5
            for idx, (rotulo, val) in enumerate(cards):
                cx = x0 + idx * (cw + 6)
                c.setFillColor(colors.HexColor("#eff6ff") if idx == 4 else colors.HexColor("#f8fafc"))
                c.setStrokeColor(colors.HexColor("#93c5fd") if idx == 4 else colors.HexColor("#cbd5e1"))
                c.setLineWidth(0.8)
                c.roundRect(cx, y - 34, cw, 34, 4, stroke=1, fill=1)
                c.setFillColor(colors.HexColor("#475569"))
                c.setFont("Helvetica-Bold", 6.5)
                c.drawString(cx + 6, y - 11, rotulo.upper())
                c.setFillColor(colors.HexColor("#0f172a"))
                c.setFont("Helvetica-Bold", 9.5)
                c.drawString(cx + 6, y - 26, val)
            y -= 48

        # Cabeçalho da tabela
        c.setFillColor(colors.HexColor("#0f2547"))
        c.rect(x0, y - 16, w, 16, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(x0 + 4, y - 11, "Nº")
        c.drawString(x0 + 46, y - 11, "Competência")
        c.drawString(x0 + 104, y - 11, "Prestador")
        c.drawString(x0 + 315, y - 11, "Situação")
        c.drawRightString(x0 + 435, y - 11, "Serviços")
        c.drawRightString(x1 - 4, y - 11, "Líquido")
        return y - 18

    def desenhar_rodape_capa(pagina_capa: int) -> None:
        c.setFillColor(colors.HexColor("#94a3b8"))
        c.setFont("Helvetica", 6.5)
        c.drawString(x0, margem - 4, "Telesys Tecnologia")
        c.drawRightString(x1, margem - 4, f"Resumo — Página {pagina_capa}")

    pagina_capa = 1
    y = desenhar_cabecalho_capa(pagina_capa)

    for idx, n in enumerate(notas_validas):
        if y < margem + 20:
            desenhar_rodape_capa(pagina_capa)
            c.showPage()
            pagina_capa += 1
            y = desenhar_cabecalho_capa(pagina_capa)

        if idx % 2 == 1:
            c.setFillColor(colors.HexColor("#f8fafc"))
            c.rect(x0, y - 13, w, 14, stroke=0, fill=1)

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica", 7.0)
        numero = str(n.get("numero") or "-")
        comp = _fmt_data(str(n.get("competencia") or n.get("data_emissao") or ""))
        prest = str(n.get("nome_prestador") or "-")
        if len(prest) > 42:
            prest = prest[:39] + "..."
        sit = str(n.get("situacao") or "ATIVA")

        c.drawString(x0 + 4, y - 9.5, numero)
        c.drawString(x0 + 46, y - 9.5, comp)
        c.drawString(x0 + 104, y - 9.5, prest)
        c.drawString(x0 + 315, y - 9.5, sit)
        c.drawRightString(x0 + 435, y - 9.5, _fmt_moeda(float(n.get("valor_servicos") or 0), False))
        c.drawRightString(x1 - 4, y - 9.5, _fmt_moeda(float(n.get("valor_liquido") or 0), False))

        c.setStrokeColor(colors.HexColor("#e2e8f0"))
        c.setLineWidth(0.3)
        c.line(x0, y - 13, x1, y - 13)
        y -= 14

    desenhar_rodape_capa(pagina_capa)
    c.showPage()


def gerar_pdf_lote_arquivo(
    opcoes: OpcoesLotePDF,
    destino_pdf: Path,
    *,
    caminho_banco: Path | None = None,
    on_progresso: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Gera um único arquivo PDF contendo todas as notas elegíveis, com bookmarks e capa opcional.

    Nunca omite falhas em silêncio: retorna lista detalhada de todas as notas que falharam.
    """
    todas = _carregar_notas_para_lote(opcoes.nota_ids, opcoes.ordenar_por, caminho_banco)

    elegiveis: list[dict[str, Any]] = []
    ignoradas_situacao = 0
    for n in todas:
        sit = str(n.get("situacao") or "ATIVA").upper()
        if sit == "CANCELADA" and not opcoes.incluir_canceladas:
            ignoradas_situacao += 1
            continue
        if sit == "SUBSTITUIDA" and not opcoes.incluir_substituidas:
            ignoradas_situacao += 1
            continue
        elegiveis.append(n)

    if not elegiveis:
        raise ValueError(
            "Nenhuma nota elegível para gerar o PDF em lote "
            "(verifique se as notas selecionadas estão canceladas/substituídas)."
        )

    # Pré-valida e extrai os modelos antes de desenhar para que a capa reflita apenas as geradas
    modelos_prontos: list[tuple[dict[str, Any], dict[str, Any]]] = []
    falhas: list[FalhaNotaLote] = []
    total = len(elegiveis)

    for idx, nota in enumerate(elegiveis, start=1):
        xml = nota.get("xml_original") or ""
        try:
            if not xml:
                raise ValueError("XML original ausente no banco de dados.")
            modelo = extrair_modelo_danfse(
                xml,
                situacao=str(nota.get("situacao") or "ATIVA"),
                eventos=nota.get("eventos") or [],
            )
            modelos_prontos.append((nota, modelo))
        except Exception as exc:
            falhas.append(
                FalhaNotaLote(
                    nota_id=int(nota["id"]),
                    numero=str(nota.get("numero") or "-"),
                    chave_acesso=str(nota.get("chave_acesso") or "-"),
                    prestador=str(nota.get("nome_prestador") or "-"),
                    erro=str(exc),
                )
            )
        if on_progresso:
            on_progresso(idx, total * 2)

    if not modelos_prontos:
        raise ValueError("Todas as notas selecionadas falharam na leitura do XML.")

    destino_pdf.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(destino_pdf), pagesize=A4)
    c.setTitle(f"Telesys Notas - Lote {opcoes.periodo_nome_arquivo or ''}".strip())
    c.setAuthor(CREDITO_DESENVOLVEDOR)
    c.setCreator("Telesys Notas")

    if opcoes.incluir_capa:
        _desenhar_capa_resumo(
            c,
            [n for n, _ in modelos_prontos],
            cnpj_cabecalho=opcoes.cnpj_nome_arquivo,
            periodo_cabecalho=opcoes.periodo_nome_arquivo,
        )

    geradas = 0
    for idx, (nota, modelo) in enumerate(modelos_prontos, start=1):
        try:
            bookmark_key = f"nota_{nota['id']}_{idx}"
            prest_curto = (modelo["prestador"]["nome"] or "-")[:38]
            titulo_bm = f"NFS-e {modelo['numero_nfse']} — {prest_curto} ({modelo['totais']['v_liq']})"
            c.bookmarkPage(bookmark_key)
            c.addOutlineEntry(titulo_bm, bookmark_key, level=0)
            desenhar_pagina_danfse(c, modelo)
            c.showPage()
            geradas += 1
        except Exception as exc:
            falhas.append(
                FalhaNotaLote(
                    nota_id=int(nota["id"]),
                    numero=str(nota.get("numero") or "-"),
                    chave_acesso=str(nota.get("chave_acesso") or "-"),
                    prestador=str(nota.get("nome_prestador") or "-"),
                    erro=f"Erro ao desenhar PDF: {exc}",
                )
            )
        if on_progresso:
            on_progresso(total + idx, total * 2)

    c.save()

    return {
        "total_selecionadas": len(todas),
        "total_elegiveis": total,
        "ignoradas_situacao": ignoradas_situacao,
        "geradas": geradas,
        "falhas": [asdict(f) for f in falhas],
        "caminho_arquivo": str(destino_pdf),
    }


class GerenciadorPdfLote:
    """Executa geração de PDF em lote em thread separada sem travar a interface."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, EstadoJobLote] = {}

    def obter_job(self, job_id: str) -> EstadoJobLote | None:
        with self._lock:
            return self._jobs.get(job_id)

    def iniciar_job(
        self,
        opcoes: OpcoesLotePDF,
        caminho_banco: Path,
    ) -> EstadoJobLote:
        job_id = uuid.uuid4().hex[:12]
        nome_arquivo = sugerir_nome_arquivo_lote(
            cnpj=opcoes.cnpj_nome_arquivo,
            periodo=opcoes.periodo_nome_arquivo,
        )
        pasta_tmp = Path(tempfile.gettempdir()) / "telesys_nfse_lotes"
        pasta_tmp.mkdir(parents=True, exist_ok=True)
        destino = pasta_tmp / f"{job_id}_{nome_arquivo}"

        job = EstadoJobLote(
            job_id=job_id,
            status="PROCESSANDO",
            total_selecionadas=len(opcoes.nota_ids),
            nome_arquivo=nome_arquivo,
            caminho_arquivo=str(destino),
            mensagem="Preparando geração do PDF em lote...",
        )
        with self._lock:
            self._jobs[job_id] = job

        def _worker() -> None:
            def _progresso(atual: int, maximo: int) -> None:
                pct = int(min(99, round((atual / max(1, maximo)) * 100)))
                with self._lock:
                    job.processadas = atual
                    job.percentual = pct
                    job.mensagem = f"Gerando DANFSe em lote ({pct}%)..."

            try:
                res = gerar_pdf_lote_arquivo(
                    opcoes,
                    destino,
                    caminho_banco=caminho_banco,
                    on_progresso=_progresso,
                )
                with self._lock:
                    job.status = "CONCLUIDO"
                    job.total_selecionadas = res["total_selecionadas"]
                    job.total_elegiveis = res["total_elegiveis"]
                    job.ignoradas_situacao = res["ignoradas_situacao"]
                    job.geradas = res["geradas"]
                    job.falhas = res["falhas"]
                    job.percentual = 100
                    if job.falhas:
                        job.mensagem = (
                            f"PDF gerado com {job.geradas} nota(s), mas {len(job.falhas)} nota(s) falharam."
                        )
                    else:
                        job.mensagem = f"PDF em lote concluído com {job.geradas} nota(s)."
            except Exception as exc:
                with self._lock:
                    job.status = "ERRO"
                    job.mensagem = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return job
