"""Gerador de DANFE modelo 55 (MOC + NT 2026.010 v1.10) em ReportLab, estritamente a partir do XML da NF-e."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from reportlab.graphics.barcode import code128
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from telesys_nfse.banco.repositorios.empresa_repo import formatar_cnpj, normalizar_cnpj
from telesys_nfse.nfe.parser_nfe import extrair_dados_danfe
from telesys_nfse.pdf.qrcode_util import gerar_qrcode_reader

MAPA_MOD_FRETE = {
    "0": "0 - Emitente (CIF)",
    "1": "1 - Destinatário (FOB)",
    "2": "2 - Terceiros",
    "3": "3 - Próprio Remetente",
    "4": "4 - Próprio Destinatário",
    "9": "9 - Sem Frete",
}

MAPA_CRT = {
    "1": "1 - Simples Nacional",
    "2": "2 - Simples Nacional (Excesso)",
    "3": "3 - Regime Normal",
    "4": "4 - MEI",
}

RODAPE_SISTEMA = "Telesys Tecnologia"


def _fmt_num(valor: float | None, casas: int = 2) -> str:
    if valor is None:
        return ""
    texto = f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return texto


def _fmt_num_adaptativo(valor: float | None, min_casas: int = 2, max_casas: int = 4) -> str:
    if valor is None:
        return ""
    bruto = f"{valor:.{max_casas}f}".rstrip("0")
    parte_int, _, parte_dec = bruto.partition(".")
    if len(parte_dec) < min_casas:
        parte_dec = parte_dec.ljust(min_casas, "0")
    int_fmt = f"{int(parte_int):,}".replace(",", ".")
    return f"{int_fmt},{parte_dec}"


def _fmt_chave(chave: str) -> str:
    limpa = "".join(ch for ch in (chave or "") if ch.isalnum())
    return " ".join(limpa[i : i + 4] for i in range(0, len(limpa), 4))


def _fmt_nf(numero: str) -> str:
    dig = "".join(ch for ch in (numero or "") if ch.isdigit())
    if not dig:
        return numero or "-"
    dig = dig.zfill(9)
    return f"{dig[:-6]}.{dig[-6:-3]}.{dig[-3:]}"


def _fmt_serie(serie: str) -> str:
    dig = "".join(ch for ch in (serie or "") if ch.isdigit())
    return dig.zfill(3) if dig else (serie or "-")


def _fmt_doc(doc: str) -> str:
    if not doc:
        return ""
    norm = normalizar_cnpj(doc)
    if len(norm) == 14:
        return formatar_cnpj(norm)
    dig = "".join(ch for ch in doc if ch.isdigit())
    if len(dig) == 11:
        return f"{dig[:3]}.{dig[3:6]}.{dig[6:9]}-{dig[9:]}"
    return doc


def _fmt_cep(cep: str) -> str:
    dig = "".join(ch for ch in (cep or "") if ch.isdigit())
    if len(dig) == 8:
        return f"{dig[:5]}-{dig[5:]}"
    return cep or ""


def _fmt_fone(fone: str) -> str:
    dig = "".join(ch for ch in (fone or "") if ch.isdigit())
    if len(dig) == 11:
        return f"({dig[:2]}) {dig[2:7]}-{dig[7:]}"
    if len(dig) == 10:
        return f"({dig[:2]}) {dig[2:6]}-{dig[6:]}"
    return fone or ""


def _fmt_data(iso: str) -> str:
    if not iso:
        return ""
    parte = iso.strip()[:10]
    p = parte.split("-")
    if len(p) == 3:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return parte


def _fmt_hora(iso: str) -> str:
    if not iso or "T" not in iso:
        return ""
    resto = iso.split("T", 1)[1]
    return resto[:8]


def _fmt_data_hora(iso: str) -> str:
    d = _fmt_data(iso)
    h = _fmt_hora(iso)
    return f"{d} {h}".strip()


def _quebrar_linhas(canvas: Canvas, texto: str, fonte: str, tamanho: float, largura_max: float) -> list[str]:
    if not texto:
        return []
    linhas_finais: list[str] = []
    for paragrafo in str(texto).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not paragrafo.strip():
            linhas_finais.append("")
            continue
        palavras = paragrafo.split(" ")
        atual = ""
        for pal in palavras:
            cand = f"{atual} {pal}".strip() if atual else pal
            if canvas.stringWidth(cand, fonte, tamanho) <= largura_max:
                atual = cand
            else:
                if atual:
                    linhas_finais.append(atual)
                # Quebra forçada de palavra longa (ex.: chave de acesso ou texto sem espaço)
                if canvas.stringWidth(pal, fonte, tamanho) > largura_max:
                    pedaco = ""
                    for ch in pal:
                        if canvas.stringWidth(pedaco + ch, fonte, tamanho) <= largura_max:
                            pedaco += ch
                        else:
                            if pedaco:
                                linhas_finais.append(pedaco)
                            pedaco = ch
                    atual = pedaco
                else:
                    atual = pal
        if atual:
            linhas_finais.append(atual)
    return linhas_finais


def _truncar_texto(canvas: Canvas, texto: str, fonte: str, tamanho: float, largura_max: float) -> str:
    if not texto:
        return ""
    if canvas.stringWidth(texto, fonte, tamanho) <= largura_max:
        return texto
    elipse = "…"
    t = texto
    while t and canvas.stringWidth(t + elipse, fonte, tamanho) > largura_max:
        t = t[:-1]
    return (t + elipse) if t else ""


class _DesenhistaDANFE:
    """Desenha um DANFE modelo 55 completo em páginas A4 retrato no Canvas ReportLab."""

    def __init__(
        self,
        canvas: Canvas,
        dados: dict[str, Any],
        situacao: str = "AUTORIZADA",
        eventos: list[dict[str, Any]] | None = None,
    ) -> None:
        self.c = canvas
        self.dados = dados
        self.situacao = (situacao or "AUTORIZADA").upper()
        self.eventos = eventos or []

        self.pw, self.ph = A4
        self.mx = 6.0 * mm
        self.w = self.pw - 2 * self.mx
        self.y_top = self.ph - 6.0 * mm
        self.y_bottom = 8.0 * mm

        self.cor_borda = colors.HexColor("#1e293b")
        self.cor_label = colors.HexColor("#334155")
        self.cor_texto = colors.HexColor("#0f172a")
        self.cor_titulo_bg = colors.HexColor("#f1f5f9")
        self.cor_zebra = colors.HexColor("#f8fafc")

    # ── Primitivas de desenho ────────────────────────────────────────────────

    def _caixa(
        self,
        x: float,
        y_topo: float,
        w: float,
        h: float,
        *,
        rotulo: str = "",
        valor: str = "",
        alinhamento: str = "left",
        negrito: bool = True,
        tamanho_valor: float = 7.2,
        preenchimento: colors.Color | None = None,
    ) -> None:
        y = y_topo - h
        self.c.saveState()
        if preenchimento is not None:
            self.c.setFillColor(preenchimento)
            self.c.rect(x, y, w, h, stroke=0, fill=1)
        self.c.setStrokeColor(self.cor_borda)
        self.c.setLineWidth(0.55)
        self.c.rect(x, y, w, h, stroke=1, fill=0)

        if rotulo:
            self.c.setFillColor(self.cor_label)
            self.c.setFont("Helvetica", 4.6)
            self.c.drawString(x + 1.2 * mm, y_topo - 2.1 * mm, rotulo.upper())

        if valor:
            fonte = "Helvetica-Bold" if negrito else "Helvetica"
            self.c.setFillColor(self.cor_texto)
            self.c.setFont(fonte, tamanho_valor)
            txt = _truncar_texto(self.c, valor, fonte, tamanho_valor, w - 2.4 * mm)
            y_val = y + 1.45 * mm
            if alinhamento == "right":
                self.c.drawRightString(x + w - 1.2 * mm, y_val, txt)
            elif alinhamento == "center":
                self.c.drawCentredString(x + w / 2, y_val, txt)
            else:
                self.c.drawString(x + 1.2 * mm, y_val, txt)
        self.c.restoreState()

    def _titulo_secao(self, y_topo: float, titulo: str) -> float:
        h = 3.6 * mm
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 5.8)
        self.c.drawString(self.mx + 0.4 * mm, y_topo - h + 0.9 * mm, titulo.upper())
        self.c.restoreState()
        return y_topo - h

    def _marca_dagua_e_rodape(self) -> None:
        ide = self.dados["identificacao"]
        texto_marca = ""
        cor_marca = colors.Color(0.82, 0.12, 0.12, alpha=0.18)
        if self.situacao == "CANCELADA":
            texto_marca = "NF-e CANCELADA"
        elif ide.get("tp_amb") == "2":
            texto_marca = "SEM VALOR FISCAL - HOMOLOGAÇÃO"
            cor_marca = colors.Color(0.35, 0.35, 0.35, alpha=0.18)

        if texto_marca:
            self.c.saveState()
            self.c.translate(self.pw / 2, self.ph / 2)
            self.c.rotate(38)
            self.c.setFillColor(cor_marca)
            self.c.setFont("Helvetica-Bold", 36 if len(texto_marca) < 20 else 24)
            self.c.drawCentredString(0, 0, texto_marca)
            self.c.restoreState()

        # Rodapé discreto (apenas crédito do sistema)
        self.c.saveState()
        self.c.setFillColor(colors.HexColor("#64748b"))
        self.c.setFont("Helvetica", 5.6)
        self.c.drawRightString(self.mx + self.w, 4.2 * mm, RODAPE_SISTEMA)
        self.c.restoreState()

    # ── Blocos do DANFE ──────────────────────────────────────────────────────

    def _desenhar_canhoto(self, y_topo: float) -> float:
        ide = self.dados["identificacao"]
        emit = self.dados["emitente"]
        dest = self.dados["destinatario"]
        tot = self.dados["totais"]

        h_total = 15.5 * mm
        w_dir = 34.0 * mm
        w_esq = self.w - w_dir
        h_sup = 8.0 * mm
        h_inf = h_total - h_sup

        # Texto do canhoto
        self._caixa(self.mx, y_topo, w_esq, h_sup)
        texto_rec = (
            f"RECEBEMOS DE {emit['nome']} OS PRODUTOS/SERVIÇOS CONSTANTES DA NOTA FISCAL ELETRÔNICA INDICADA ABAIXO. "
            f"EMISSÃO: {_fmt_data(ide['dh_emi'])}  VALOR TOTAL: R$ {_fmt_num(tot['v_nf'])}  "
            f"DESTINATÁRIO: {dest['nome']}"
        )
        linhas = _quebrar_linhas(self.c, texto_rec, "Helvetica", 5.3, w_esq - 2.6 * mm)[:3]
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica", 5.3)
        y_ln = y_topo - 2.4 * mm
        for ln in linhas:
            self.c.drawString(self.mx + 1.3 * mm, y_ln, ln)
            y_ln -= 2.1 * mm
        self.c.restoreState()

        # Data recebimento + assinatura
        w_data = 34.0 * mm
        self._caixa(self.mx, y_topo - h_sup, w_data, h_inf, rotulo="DATA DE RECEBIMENTO")
        self._caixa(self.mx + w_data, y_topo - h_sup, w_esq - w_data, h_inf, rotulo="IDENTIFICAÇÃO E ASSINATURA DO RECEBEDOR")

        # Bloco NF-e à direita
        x_dir = self.mx + w_esq
        self._caixa(x_dir, y_topo, w_dir, h_total)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 9.0)
        self.c.drawCentredString(x_dir + w_dir / 2, y_topo - 4.4 * mm, "NF-e")
        self.c.setFont("Helvetica-Bold", 7.2)
        self.c.drawCentredString(x_dir + w_dir / 2, y_topo - 9.0 * mm, f"Nº {_fmt_nf(ide['numero'])}")
        self.c.setFont("Helvetica", 6.8)
        self.c.drawCentredString(x_dir + w_dir / 2, y_topo - 13.0 * mm, f"SÉRIE {_fmt_serie(ide['serie'])}")
        self.c.restoreState()

        # Linha tracejada de destaque
        y_trace = y_topo - h_total - 1.8 * mm
        self.c.saveState()
        self.c.setStrokeColor(colors.HexColor("#64748b"))
        self.c.setLineWidth(0.5)
        self.c.setDash(2.5, 2.0)
        self.c.line(self.mx, y_trace, self.mx + self.w, y_trace)
        self.c.restoreState()

        return y_trace - 1.8 * mm

    def _desenhar_cabecalho_principal(self, y_topo: float, folha_atual: int, total_folhas: int) -> float:
        ide = self.dados["identificacao"]
        emit = self.dados["emitente"]

        h_bloco = 30.0 * mm
        w_emit = 78.0 * mm
        w_danfe = 33.0 * mm
        w_chave = self.w - w_emit - w_danfe

        # 1. Identificação do emitente
        self._caixa(self.mx, y_topo, w_emit, h_bloco, rotulo="IDENTIFICAÇÃO DO EMITENTE")
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        linhas_nome = _quebrar_linhas(self.c, emit["nome"], "Helvetica-Bold", 8.6, w_emit - 4.0 * mm)[:2]
        y_t = y_topo - 6.8 * mm
        self.c.setFont("Helvetica-Bold", 8.6)
        for ln in linhas_nome:
            self.c.drawCentredString(self.mx + w_emit / 2, y_t, ln)
            y_t -= 3.5 * mm

        end_parts = [emit["logradouro"]]
        if emit["numero"]:
            end_parts.append(emit["numero"])
        if emit["complemento"]:
            end_parts.append(emit["complemento"])
        linha_end = ", ".join(p for p in end_parts if p)
        linha_bairro = " - ".join(p for p in [emit["bairro"], f"CEP {_fmt_cep(emit['cep'])}" if emit["cep"] else ""] if p)
        linha_mun = f"{emit['municipio']} - {emit['uf']}" if emit["municipio"] else ""
        if emit["fone"]:
            linha_mun = f"{linha_mun}  Fone: {_fmt_fone(emit['fone'])}".strip()

        self.c.setFont("Helvetica", 6.5)
        for txt in (linha_end, linha_bairro, linha_mun):
            if not txt:
                continue
            for ln in _quebrar_linhas(self.c, txt, "Helvetica", 6.5, w_emit - 3.6 * mm)[:2]:
                if y_t >= (y_topo - h_bloco + 2.0 * mm):
                    self.c.drawCentredString(self.mx + w_emit / 2, y_t, ln)
                    y_t -= 2.9 * mm
        self.c.restoreState()

        # 2. Quadro DANFE central
        x_mid = self.mx + w_emit
        self._caixa(x_mid, y_topo, w_danfe, h_bloco)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 11.0)
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 5.0 * mm, "DANFE")
        self.c.setFont("Helvetica", 5.5)
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 8.2 * mm, "DOCUMENTO AUXILIAR DA")
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 10.6 * mm, "NOTA FISCAL ELETRÔNICA")

        self.c.setFont("Helvetica", 5.7)
        self.c.drawString(x_mid + 2.2 * mm, y_topo - 14.8 * mm, "0 - ENTRADA")
        self.c.drawString(x_mid + 2.2 * mm, y_topo - 17.6 * mm, "1 - SAÍDA")
        # Caixa tpNF
        self.c.setStrokeColor(self.cor_borda)
        self.c.setLineWidth(0.7)
        self.c.rect(x_mid + w_danfe - 8.2 * mm, y_topo - 18.2 * mm, 6.0 * mm, 5.4 * mm, stroke=1, fill=0)
        self.c.setFont("Helvetica-Bold", 9.0)
        self.c.drawCentredString(x_mid + w_danfe - 5.2 * mm, y_topo - 16.7 * mm, str(ide.get("tp_nf", "1")))

        self.c.setFont("Helvetica-Bold", 7.4)
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 22.3 * mm, f"Nº {_fmt_nf(ide['numero'])}")
        self.c.setFont("Helvetica-Bold", 6.8)
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 25.5 * mm, f"SÉRIE {_fmt_serie(ide['serie'])}")
        self.c.setFont("Helvetica", 6.5)
        self.c.drawCentredString(x_mid + w_danfe / 2, y_topo - 28.4 * mm, f"FOLHA {folha_atual}/{total_folhas}")
        self.c.restoreState()

        # 3. Código de barras + Chave de Acesso
        x_dir = x_mid + w_danfe
        h_bar = 14.0 * mm
        h_ch = 8.5 * mm
        h_msg = h_bloco - h_bar - h_ch

        self._caixa(x_dir, y_topo, w_chave, h_bar)
        chave_limpa = "".join(ch for ch in ide.get("chave_acesso", "") if ch.isalnum())
        if len(chave_limpa) == 44:
            bc = code128.Code128(chave_limpa, barHeight=10.8 * mm, barWidth=0.72, quiet=False)
            largura_disp = w_chave - 4.0 * mm
            if bc.width > largura_disp:
                escala = largura_disp / bc.width
                bc = code128.Code128(chave_limpa, barHeight=10.8 * mm, barWidth=0.72 * escala, quiet=False)
            bx = x_dir + (w_chave - bc.width) / 2
            by = y_topo - h_bar + 1.6 * mm
            bc.drawOn(self.c, bx, by)

        self._caixa(
            x_dir,
            y_topo - h_bar,
            w_chave,
            h_ch,
            rotulo="CHAVE DE ACESSO",
            valor=_fmt_chave(chave_limpa),
            alinhamento="center",
            tamanho_valor=6.7,
        )

        self._caixa(x_dir, y_topo - h_bar - h_ch, w_chave, h_msg)
        self.c.saveState()
        self.c.setFillColor(self.cor_label)
        self.c.setFont("Helvetica", 5.5)
        self.c.drawCentredString(
            x_dir + w_chave / 2,
            y_topo - h_bar - h_ch - 3.1 * mm,
            "Consulta de autenticidade no portal nacional da NF-e",
        )
        self.c.setFont("Helvetica-Bold", 5.6)
        self.c.drawCentredString(
            x_dir + w_chave / 2,
            y_topo - h_bar - h_ch - 5.8 * mm,
            "www.nfe.fazenda.gov.br/portal ou no site da SEFAZ Autorizadora",
        )
        self.c.restoreState()

        # Linha 2: Natureza da Operação + Protocolo
        y = y_topo - h_bloco
        h_l2 = 6.8 * mm
        w_nat = w_emit + w_danfe
        prot_txt = ""
        if ide.get("protocolo"):
            dh_p = _fmt_data_hora(ide.get("dh_recbto", ""))
            prot_txt = f"{ide['protocolo']} - {dh_p}" if dh_p else ide["protocolo"]
        elif self.situacao == "CANCELADA":
            prot_txt = "NF-e CANCELADA"
        self._caixa(self.mx, y, w_nat, h_l2, rotulo="NATUREZA DA OPERAÇÃO", valor=ide.get("nat_op", ""), tamanho_valor=6.9)
        self._caixa(
            self.mx + w_nat,
            y,
            w_chave,
            h_l2,
            rotulo="PROTOCOLO DE AUTORIZAÇÃO DE USO",
            valor=prot_txt,
            alinhamento="center",
            tamanho_valor=6.9,
        )

        # Linha 3: IE + IEST + CNPJ/CPF + CRT (NT 2026.010 item 4.2)
        y -= h_l2
        h_l3 = 6.8 * mm
        w1 = 48.0 * mm
        w2 = 48.0 * mm
        w3 = 50.0 * mm
        w4 = self.w - w1 - w2 - w3
        crt_cod = emit.get("crt", "")
        crt_txt = MAPA_CRT.get(crt_cod, crt_cod)
        self._caixa(self.mx, y, w1, h_l3, rotulo="INSCRIÇÃO ESTADUAL", valor=emit.get("ie", ""))
        self._caixa(self.mx + w1, y, w2, h_l3, rotulo="INSC. ESTADUAL DO SUBST. TRIBUTÁRIO", valor=emit.get("iest", ""))
        self._caixa(self.mx + w1 + w2, y, w3, h_l3, rotulo="CNPJ / CPF", valor=_fmt_doc(emit.get("documento", "")))
        self._caixa(self.mx + w1 + w2 + w3, y, w4, h_l3, rotulo="CÓDIGO DO REGIME TRIBUTÁRIO", valor=crt_txt, tamanho_valor=6.6)

        return y - h_l3 - 1.4 * mm

    def _desenhar_destinatario(self, y_topo: float) -> float:
        ide = self.dados["identificacao"]
        dest = self.dados["destinatario"]

        y = self._titulo_secao(y_topo, "DESTINATÁRIO / REMETENTE")
        h = 6.6 * mm
        w_dt = 30.0 * mm

        # Linha 1
        w_cnpj = 42.0 * mm
        w_nome = self.w - w_cnpj - w_dt
        self._caixa(self.mx, y, w_nome, h, rotulo="NOME / RAZÃO SOCIAL", valor=dest.get("nome", ""))
        self._caixa(self.mx + w_nome, y, w_cnpj, h, rotulo="CNPJ / CPF", valor=_fmt_doc(dest.get("documento", "")))
        self._caixa(
            self.mx + w_nome + w_cnpj,
            y,
            w_dt,
            h,
            rotulo="DATA DA EMISSÃO",
            valor=_fmt_data(ide.get("dh_emi", "")),
            alinhamento="center",
        )
        y -= h

        # Linha 2
        end_dest = dest.get("logradouro", "")
        if dest.get("numero"):
            end_dest = f"{end_dest}, {dest['numero']}" if end_dest else dest["numero"]
        if dest.get("complemento"):
            end_dest = f"{end_dest} - {dest['complemento']}" if end_dest else dest["complemento"]

        w_end = 94.0 * mm
        w_bai = 46.0 * mm
        w_cep = self.w - w_end - w_bai - w_dt
        self._caixa(self.mx, y, w_end, h, rotulo="ENDEREÇO", valor=end_dest)
        self._caixa(self.mx + w_end, y, w_bai, h, rotulo="BAIRRO / DISTRITO", valor=dest.get("bairro", ""))
        self._caixa(self.mx + w_end + w_bai, y, w_cep, h, rotulo="CEP", valor=_fmt_cep(dest.get("cep", "")), alinhamento="center")
        self._caixa(
            self.mx + w_end + w_bai + w_cep,
            y,
            w_dt,
            h,
            rotulo="DATA DA ENTRADA / SAÍDA",
            valor=_fmt_data(ide.get("dh_sai_ent", "")),
            alinhamento="center",
        )
        y -= h

        # Linha 3
        w_mun = 76.0 * mm
        w_uf = 12.0 * mm
        w_fone = 38.0 * mm
        w_ie = self.w - w_mun - w_uf - w_fone - w_dt
        self._caixa(self.mx, y, w_mun, h, rotulo="MUNICÍPIO", valor=dest.get("municipio", ""))
        self._caixa(self.mx + w_mun, y, w_uf, h, rotulo="UF", valor=dest.get("uf", ""), alinhamento="center")
        self._caixa(self.mx + w_mun + w_uf, y, w_fone, h, rotulo="FONE / FAX", valor=_fmt_fone(dest.get("fone", "")))
        self._caixa(self.mx + w_mun + w_uf + w_fone, y, w_ie, h, rotulo="INSCRIÇÃO ESTADUAL", valor=dest.get("ie", ""))
        self._caixa(
            self.mx + w_mun + w_uf + w_fone + w_ie,
            y,
            w_dt,
            h,
            rotulo="HORA DA ENTRADA / SAÍDA",
            valor=_fmt_hora(ide.get("dh_sai_ent", "")),
            alinhamento="center",
        )
        return y - h - 1.4 * mm

    def _desenhar_fatura_duplicatas(self, y_topo: float) -> float:
        dups = self.dados.get("duplicatas") or []
        fat = self.dados.get("fatura")
        if not dups and not fat:
            return y_topo

        y = self._titulo_secao(y_topo, "FATURA / DUPLICATAS")
        if dups:
            colunas = 4
            w_col = self.w / colunas
            h_linha = 8.2 * mm
            exibir = dups[:8]
            for idx in range(0, len(exibir), colunas):
                grupo = exibir[idx : idx + colunas]
                for c_idx, dup in enumerate(grupo):
                    x = self.mx + c_idx * w_col
                    self._caixa(x, y, w_col, h_linha)
                    self.c.saveState()
                    self.c.setFillColor(self.cor_label)
                    self.c.setFont("Helvetica", 5.2)
                    self.c.drawString(x + 1.4 * mm, y - 2.4 * mm, "Num.")
                    self.c.drawString(x + 1.4 * mm, y - 4.9 * mm, "Venc.")
                    self.c.drawString(x + 1.4 * mm, y - 7.3 * mm, "Valor")
                    self.c.setFillColor(self.cor_texto)
                    self.c.setFont("Helvetica-Bold", 6.0)
                    self.c.drawRightString(x + w_col - 1.4 * mm, y - 2.4 * mm, dup.get("numero", ""))
                    self.c.drawRightString(x + w_col - 1.4 * mm, y - 4.9 * mm, _fmt_data(dup.get("vencimento", "")))
                    self.c.drawRightString(x + w_col - 1.4 * mm, y - 7.3 * mm, f"R$ {_fmt_num(dup.get('valor', 0.0))}")
                    self.c.restoreState()
                y -= h_linha
            return y - 1.4 * mm

        # Caso tenha apenas fatura sem duplicatas
        h = 6.2 * mm
        w4 = self.w / 4
        self._caixa(self.mx, y, w4, h, rotulo="NÚMERO DA FATURA", valor=fat.get("numero", ""))
        self._caixa(self.mx + w4, y, w4, h, rotulo="VALOR ORIGINAL", valor=_fmt_num(fat.get("valor_orig")), alinhamento="right")
        self._caixa(self.mx + 2 * w4, y, w4, h, rotulo="VALOR DESCONTO", valor=_fmt_num(fat.get("valor_desc")), alinhamento="right")
        self._caixa(self.mx + 3 * w4, y, w4, h, rotulo="VALOR LÍQUIDO", valor=_fmt_num(fat.get("valor_liq")), alinhamento="right")
        return y - h - 1.4 * mm

    def _desenhar_calculo_imposto(self, y_topo: float) -> float:
        t = self.dados["totais"]
        y = self._titulo_secao(y_topo, "CÁLCULO DO IMPOSTO")
        h = 6.4 * mm

        # Linha 1 (ICMS / PIS / Total Produtos)
        cols1 = [
            ("BASE DE CÁLC. DO ICMS", _fmt_num(t["v_bc"])),
            ("VALOR DO ICMS", _fmt_num(t["v_icms"])),
            ("BASE DE CÁLC. ICMS ST", _fmt_num(t["v_bcst"])),
            ("VALOR DO ICMS SUBST.", _fmt_num(t["v_st"])),
            ("V. IMP. IMPORTAÇÃO", _fmt_num(t["v_ii"])),
            ("VALOR DO PIS", _fmt_num(t["v_pis"])),
            ("V. TOTAL PRODUTOS", _fmt_num(t["v_prod"])),
        ]
        w_c = self.w / len(cols1)
        for i, (rot, val) in enumerate(cols1):
            self._caixa(self.mx + i * w_c, y, w_c, h, rotulo=rot, valor=val, alinhamento="right", tamanho_valor=6.9)
        y -= h

        # Linha 2 (Frete / Seguro / Desconto / Outras / IPI / COFINS / Total Nota)
        cols2 = [
            ("VALOR DO FRETE", _fmt_num(t["v_frete"])),
            ("VALOR DO SEGURO", _fmt_num(t["v_seg"])),
            ("DESCONTO", _fmt_num(t["v_desc"])),
            ("OUTRAS DESPESAS", _fmt_num(t["v_outro"])),
            ("VALOR TOTAL IPI", _fmt_num(t["v_ipi"])),
            ("VALOR DA COFINS", _fmt_num(t["v_cofins"])),
            ("V. TOTAL DA NOTA", _fmt_num(t["v_nf"])),
        ]
        for i, (rot, val) in enumerate(cols2):
            bg = self.cor_titulo_bg if i == len(cols2) - 1 else None
            self._caixa(
                self.mx + i * w_c,
                y,
                w_c,
                h,
                rotulo=rot,
                valor=val,
                alinhamento="right",
                tamanho_valor=7.4 if i == len(cols2) - 1 else 6.9,
                preenchimento=bg,
            )
        y -= h

        # Linha facultativa FCP / DIFAL (NT 2026.010 item 4.6: exibir somente se presente/positivo)
        if any(t[k] > 0 for k in ("v_fcp", "v_fcpst", "v_icms_uf_dest", "v_fcp_uf_dest")):
            cols_fcp = [
                ("VALOR DO FCP", _fmt_num(t["v_fcp"])),
                ("VALOR DO FCP RETIDO ST", _fmt_num(t["v_fcpst"])),
                ("VALOR DO DIFAL UF DEST.", _fmt_num(t["v_icms_uf_dest"])),
                ("VALOR DO FCP UF DEST.", _fmt_num(t["v_fcp_uf_dest"])),
            ]
            w_f = self.w / len(cols_fcp)
            for i, (rot, val) in enumerate(cols_fcp):
                self._caixa(self.mx + i * w_f, y, w_f, h, rotulo=rot, valor=val, alinhamento="right", tamanho_valor=6.8)
            y -= h

        y -= 1.2 * mm

        # Bloco NT 2026.010 item 4.1: TOTAL DO IBS / CBS / IS (exibido quando presente no XML)
        if t.get("tem_ibscbs_tot"):
            y = self._titulo_secao(y, "TOTAL DO IBS / CBS / IS")
            cols_rtc = [
                ("VALOR DA CBS", _fmt_num(t["v_cbs"])),
                ("VALOR DO IBS UF", _fmt_num(t["v_ibs_uf"])),
                ("VALOR DO IBS MUNICÍPIO", _fmt_num(t["v_ibs_mun"])),
                ("VALOR DO IMPOSTO SELETIVO", _fmt_num(t["v_is"])),
            ]
            w_r = self.w / len(cols_rtc)
            for i, (rot, val) in enumerate(cols_rtc):
                self._caixa(self.mx + i * w_r, y, w_r, h, rotulo=rot, valor=val, alinhamento="right", tamanho_valor=6.9)
            y -= h

            if any(t[k] > 0 for k in ("v_ibs_mono", "v_cbs_mono", "v_ibs_mono_reten", "v_cbs_mono_reten")):
                cols_mono = [
                    ("VALOR DO IBS MONOFÁSICO", _fmt_num(t["v_ibs_mono"])),
                    ("VALOR DA CBS MONOFÁSICA", _fmt_num(t["v_cbs_mono"])),
                    ("VALOR IBS MONOF. RETENÇÃO", _fmt_num(t["v_ibs_mono_reten"])),
                    ("VALOR CBS MONOF. RETENÇÃO", _fmt_num(t["v_cbs_mono_reten"])),
                ]
                for i, (rot, val) in enumerate(cols_mono):
                    self._caixa(self.mx + i * w_r, y, w_r, h, rotulo=rot, valor=val, alinhamento="right", tamanho_valor=6.8)
                y -= h
            y -= 1.2 * mm

        # Bloco facultativo ISSQN (somente quando presente no XML)
        if t.get("tem_issqn_tot"):
            y = self._titulo_secao(y, "CÁLCULO DO ISSQN")
            w_i = self.w / 4
            self._caixa(self.mx, y, w_i, h, rotulo="INSCRIÇÃO MUNICIPAL", valor=self.dados["emitente"].get("im", ""))
            self._caixa(self.mx + w_i, y, w_i, h, rotulo="VALOR TOTAL DOS SERVIÇOS", valor=_fmt_num(t["issqn_v_serv"]), alinhamento="right")
            self._caixa(self.mx + 2 * w_i, y, w_i, h, rotulo="BASE DE CÁLCULO DO ISSQN", valor=_fmt_num(t["issqn_v_bc"]), alinhamento="right")
            self._caixa(self.mx + 3 * w_i, y, w_i, h, rotulo="VALOR DO ISSQN", valor=_fmt_num(t["issqn_v_iss"]), alinhamento="right")
            y -= h + 1.2 * mm

        return y

    def _desenhar_transportador(self, y_topo: float) -> float:
        tr = self.dados["transporte"]
        y = self._titulo_secao(y_topo, "TRANSPORTADOR / VOLUMES TRANSPORTADOS")
        h = 6.4 * mm

        # Linha 1
        w_raz = 72.0 * mm
        w_frt = 34.0 * mm
        w_antt = 22.0 * mm
        w_plc = 22.0 * mm
        w_uf = 10.0 * mm
        w_doc = self.w - w_raz - w_frt - w_antt - w_plc - w_uf
        frete_txt = MAPA_MOD_FRETE.get(tr.get("mod_frete", ""), tr.get("mod_frete", ""))
        self._caixa(self.mx, y, w_raz, h, rotulo="RAZÃO SOCIAL", valor=tr.get("nome", ""))
        self._caixa(self.mx + w_raz, y, w_frt, h, rotulo="FRETE POR CONTA", valor=frete_txt, tamanho_valor=6.5)
        self._caixa(self.mx + w_raz + w_frt, y, w_antt, h, rotulo="CÓDIGO ANTT", valor=tr.get("rntc", ""))
        self._caixa(self.mx + w_raz + w_frt + w_antt, y, w_plc, h, rotulo="PLACA DO VEÍCULO", valor=tr.get("placa", ""), alinhamento="center")
        self._caixa(self.mx + w_raz + w_frt + w_antt + w_plc, y, w_uf, h, rotulo="UF", valor=tr.get("veic_uf", ""), alinhamento="center")
        self._caixa(self.mx + w_raz + w_frt + w_antt + w_plc + w_uf, y, w_doc, h, rotulo="CNPJ / CPF", valor=_fmt_doc(tr.get("documento", "")))
        y -= h

        # Linha 2
        w_end = 90.0 * mm
        w_mun = 62.0 * mm
        w_uf2 = 10.0 * mm
        w_ie = self.w - w_end - w_mun - w_uf2
        self._caixa(self.mx, y, w_end, h, rotulo="ENDEREÇO", valor=tr.get("endereco", ""))
        self._caixa(self.mx + w_end, y, w_mun, h, rotulo="MUNICÍPIO", valor=tr.get("municipio", ""))
        self._caixa(self.mx + w_end + w_mun, y, w_uf2, h, rotulo="UF", valor=tr.get("uf", ""), alinhamento="center")
        self._caixa(self.mx + w_end + w_mun + w_uf2, y, w_ie, h, rotulo="INSCRIÇÃO ESTADUAL", valor=tr.get("ie", ""))
        y -= h

        # Linha 3 (primeiro volume ou vazio)
        vol = (tr.get("volumes") or [{}])[0]
        w_v = [26.0 * mm, 40.0 * mm, 34.0 * mm, 30.0 * mm, 34.0 * mm, self.w - 164.0 * mm]
        vals_v = [
            ("QUANTIDADE", vol.get("quantidade", "")),
            ("ESPÉCIE", vol.get("especie", "")),
            ("MARCA", vol.get("marca", "")),
            ("NUMERAÇÃO", vol.get("numeracao", "")),
            ("PESO BRUTO", _fmt_num(vol.get("peso_bruto"), 3) if vol.get("peso_bruto") is not None else ""),
            ("PESO LÍQUIDO", _fmt_num(vol.get("peso_liquido"), 3) if vol.get("peso_liquido") is not None else ""),
        ]
        x_cur = self.mx
        for (rot, val), w_col in zip(vals_v, w_v):
            alin = "right" if "PESO" in rot else "left"
            self._caixa(x_cur, y, w_col, h, rotulo=rot, valor=val, alinhamento=alin)
            x_cur += w_col

        return y - h - 1.4 * mm

    # ── Tabela de Itens com Paginação Exata ──────────────────────────────────

    def _colunas_itens(self) -> list[tuple[str, float, str]]:
        # Soma exata = 198.0 mm
        return [
            ("CÓD. PROD.", 15.0 * mm, "left"),
            ("DESCRIÇÃO DO PRODUTO / SERVIÇO", 52.0 * mm, "left"),
            ("NCM/SH", 13.0 * mm, "center"),
            ("CST", 8.0 * mm, "center"),
            ("CFOP", 8.5 * mm, "center"),
            ("UN", 7.0 * mm, "center"),
            ("QUANT.", 14.5 * mm, "right"),
            ("VLR UNIT.", 14.0 * mm, "right"),
            ("VLR TOTAL", 15.0 * mm, "right"),
            ("B.C. ICMS", 13.5 * mm, "right"),
            ("VLR ICMS", 12.5 * mm, "right"),
            ("VLR IPI", 8.0 * mm, "right"),
            ("AL. ICMS", 8.5 * mm, "right"),
            ("AL. IPI", 8.5 * mm, "right"),
        ]

    def _preparar_linhas_itens(self) -> list[dict[str, Any]]:
        cols = self._colunas_itens()
        w_desc = cols[1][1] - 2.0 * mm
        preparados: list[dict[str, Any]] = []

        for item in self.dados.get("itens") or []:
            desc_linhas = _quebrar_linhas(self.c, item.get("descricao", ""), "Helvetica", 5.8, w_desc)
            extras: list[str] = []
            if item.get("p_red_bc"):
                extras.append(f"pRedBC={_fmt_num(item['p_red_bc'])}%")
            if item.get("c_class_trib"):
                extras.append(f"cClassTrib={item['c_class_trib']}")
            if item.get("valor_desc"):
                extras.append(f"Desc={_fmt_num(item['valor_desc'])}")
            if extras:
                desc_linhas.extend(_quebrar_linhas(self.c, " | ".join(extras), "Helvetica", 5.2, w_desc))
            if item.get("inf_ad_prod"):
                desc_linhas.extend(_quebrar_linhas(self.c, item["inf_ad_prod"], "Helvetica", 5.2, w_desc))

            sub_ibscbs = ""
            if item.get("tem_ibscbs_valores"):
                partes = []
                if item.get("bc_ibscbs") is not None:
                    partes.append(f"BC IBS/CBS: {_fmt_num(item['bc_ibscbs'])}")
                if item.get("v_ibs_uf") is not None or item.get("p_ibs_uf") is not None:
                    partes.append(f"IBS UF ({_fmt_num(item.get('p_ibs_uf') or 0)}%): {_fmt_num(item.get('v_ibs_uf') or 0)}")
                if item.get("v_ibs_mun") is not None or item.get("p_ibs_mun") is not None:
                    partes.append(f"IBS Mun ({_fmt_num(item.get('p_ibs_mun') or 0)}%): {_fmt_num(item.get('v_ibs_mun') or 0)}")
                if item.get("v_cbs") is not None or item.get("p_cbs") is not None:
                    partes.append(f"CBS ({_fmt_num(item.get('p_cbs') or 0)}%): {_fmt_num(item.get('v_cbs') or 0)}")
                if item.get("v_is"):
                    partes.append(f"IS ({_fmt_num(item.get('p_is') or 0)}%): {_fmt_num(item['v_is'])}")
                sub_ibscbs = " · ".join(partes)

            n_linhas = max(1, len(desc_linhas))
            altura = max(4.2 * mm, n_linhas * 2.4 * mm + 1.6 * mm)
            if sub_ibscbs:
                altura += 2.6 * mm

            preparados.append(
                {
                    "item": item,
                    "desc_linhas": desc_linhas or [item.get("descricao", "")],
                    "sub_ibscbs": sub_ibscbs,
                    "altura": altura,
                }
            )
        return preparados

    def _desenhar_cabecalho_tabela_itens(self, y_topo: float) -> float:
        cols = self._colunas_itens()
        h = 5.2 * mm
        x = self.mx
        self.c.saveState()
        for titulo, w_col, _ in cols:
            self.c.setFillColor(self.cor_titulo_bg)
            self.c.rect(x, y_topo - h, w_col, h, stroke=0, fill=1)
            self.c.setStrokeColor(self.cor_borda)
            self.c.setLineWidth(0.55)
            self.c.rect(x, y_topo - h, w_col, h, stroke=1, fill=0)
            self.c.setFillColor(self.cor_texto)
            self.c.setFont("Helvetica-Bold", 4.7)
            linhas = _quebrar_linhas(self.c, titulo, "Helvetica-Bold", 4.7, w_col - 1.2 * mm)[:2]
            if len(linhas) == 1:
                self.c.drawCentredString(x + w_col / 2, y_topo - 3.2 * mm, linhas[0])
            else:
                self.c.drawCentredString(x + w_col / 2, y_topo - 2.2 * mm, linhas[0])
                self.c.drawCentredString(x + w_col / 2, y_topo - 4.3 * mm, linhas[1])
            x += w_col
        self.c.restoreState()
        return y_topo - h

    def _desenhar_bloco_itens(
        self,
        y_topo: float,
        y_limite_inferior: float,
        itens_pagina: list[dict[str, Any]],
    ) -> None:
        y = self._titulo_secao(y_topo, "DADOS DOS PRODUTOS / SERVIÇOS")
        y_dados_topo = self._desenhar_cabecalho_tabela_itens(y)
        cols = self._colunas_itens()

        # Moldura externa da área de itens até y_limite_inferior
        h_area = max(6.0 * mm, y_dados_topo - y_limite_inferior)
        self.c.saveState()
        self.c.setStrokeColor(self.cor_borda)
        self.c.setLineWidth(0.55)
        self.c.rect(self.mx, y_dados_topo - h_area, self.w, h_area, stroke=1, fill=0)
        # Linhas verticais das colunas
        x = self.mx
        self.c.setStrokeColor(colors.HexColor("#cbd5e1"))
        self.c.setLineWidth(0.35)
        for _, w_col, _ in cols[:-1]:
            x += w_col
            self.c.line(x, y_dados_topo, x, y_dados_topo - h_area)
        self.c.restoreState()

        y_cur = y_dados_topo
        for idx, reg in enumerate(itens_pagina):
            item = reg["item"]
            h_row = reg["altura"]
            y_base = y_cur - h_row

            self.c.saveState()
            if idx % 2 == 1:
                self.c.setFillColor(self.cor_zebra)
                self.c.rect(self.mx + 0.2, y_base, self.w - 0.4, h_row, stroke=0, fill=1)

            cst_exib = f"{item.get('orig', '')}{item.get('cst', '')}"
            valores = [
                item.get("codigo", ""),
                "",  # descrição desenhada multi-linha
                item.get("ncm", ""),
                cst_exib,
                item.get("cfop", ""),
                item.get("unidade", ""),
                _fmt_num_adaptativo(item.get("quantidade", 0.0), 2, 4),
                _fmt_num_adaptativo(item.get("valor_unitario", 0.0), 2, 4),
                _fmt_num(item.get("valor_total", 0.0)),
                _fmt_num(item.get("bc_icms", 0.0)),
                _fmt_num(item.get("valor_icms", 0.0)),
                _fmt_num(item.get("valor_ipi", 0.0)) if item.get("valor_ipi") else "",
                _fmt_num(item.get("aliq_icms"), 2) if item.get("aliq_icms") is not None else "",
                _fmt_num(item.get("aliq_ipi"), 2) if item.get("aliq_ipi") is not None else "",
            ]

            self.c.setFillColor(self.cor_texto)
            self.c.setFont("Helvetica", 5.7)
            x = self.mx
            for c_idx, ((_, w_col, alin), val) in enumerate(zip(cols, valores)):
                if c_idx == 1:
                    y_d = y_cur - 2.6 * mm
                    for l_idx, ln in enumerate(reg["desc_linhas"]):
                        self.c.setFont("Helvetica", 5.7 if l_idx == 0 else 5.1)
                        self.c.drawString(x + 1.0 * mm, y_d, ln)
                        y_d -= 2.35 * mm
                elif val:
                    self.c.setFont("Helvetica", 5.6)
                    txt = _truncar_texto(self.c, val, "Helvetica", 5.6, w_col - 1.6 * mm)
                    if alin == "right":
                        self.c.drawRightString(x + w_col - 0.9 * mm, y_cur - 2.7 * mm, txt)
                    elif alin == "center":
                        self.c.drawCentredString(x + w_col / 2, y_cur - 2.7 * mm, txt)
                    else:
                        self.c.drawString(x + 0.9 * mm, y_cur - 2.7 * mm, txt)
                x += w_col

            if reg["sub_ibscbs"]:
                self.c.setFillColor(colors.HexColor("#1e40af"))
                self.c.setFont("Helvetica", 5.0)
                self.c.drawString(
                    self.mx + cols[0][1] + 1.0 * mm,
                    y_base + 0.8 * mm,
                    _truncar_texto(self.c, reg["sub_ibscbs"], "Helvetica", 5.0, self.w - cols[0][1] - 2.0 * mm),
                )

            self.c.setStrokeColor(colors.HexColor("#e2e8f0"))
            self.c.setLineWidth(0.35)
            self.c.line(self.mx, y_base, self.mx + self.w, y_base)
            self.c.restoreState()
            y_cur = y_base

    def _desenhar_dados_adicionais(self, y_topo: float, h_bloco: float) -> None:
        y = self._titulo_secao(y_topo, "DADOS ADICIONAIS")
        h_caixas = h_bloco - 3.6 * mm
        adic = self.dados["adicionais"]
        ide = self.dados["identificacao"]
        tot = self.dados["totais"]
        qr_str = adic.get("qr_code", "")

        w_qr = 26.0 * mm if qr_str else 0.0
        w_fisco = 52.0 * mm
        w_cpl = self.w - w_fisco - w_qr

        self._caixa(self.mx, y, w_cpl, h_caixas, rotulo="INFORMAÇÕES COMPLEMENTARES")
        self._caixa(self.mx + w_cpl, y, w_fisco, h_caixas, rotulo="RESERVADO AO FISCO")

        # Montar texto complementar estritamente do XML + eventos vinculados
        blocos_txt: list[str] = []
        if ide.get("nf_refs"):
            refs_fmt = ", ".join(_fmt_chave(r) for r in ide["nf_refs"])
            blocos_txt.append(f"NF-e Referenciada(s): {refs_fmt}")
        if adic.get("inf_cpl"):
            blocos_txt.append(f"Inf. Contribuinte: {adic['inf_cpl']}")
        if adic.get("inf_ad_fisco"):
            blocos_txt.append(f"Inf. Fisco: {adic['inf_ad_fisco']}")
        if tot.get("v_tot_trib"):
            blocos_txt.append(f"Valor Aproximado dos Tributos: R$ {_fmt_num(tot['v_tot_trib'])}")
        for ev in self.eventos:
            tp = ev.get("tp_evento", "")
            desc = ev.get("descricao", "") or f"Evento {tp}"
            prot = ev.get("protocolo", "")
            just = ev.get("justificativa", "")
            partes = [f"Evento {tp} ({desc})"]
            if prot:
                partes.append(f"Prot.: {prot}")
            if just:
                partes.append(just)
            blocos_txt.append(" - ".join(partes))

        texto_final = "\n".join(blocos_txt)
        linhas = _quebrar_linhas(self.c, texto_final, "Helvetica", 5.5, w_cpl - 2.8 * mm)
        max_linhas = max(1, int((h_caixas - 3.4 * mm) / (2.25 * mm)))

        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica", 5.5)
        y_ln = y - 4.0 * mm
        for ln in linhas[:max_linhas]:
            self.c.drawString(self.mx + 1.4 * mm, y_ln, ln)
            y_ln -= 2.25 * mm
        self.c.restoreState()

        if qr_str:
            x_qr = self.mx + w_cpl + w_fisco
            self._caixa(x_qr, y, w_qr, h_caixas, rotulo="QR CODE")
            qr_img = gerar_qrcode_reader(qr_str)
            lado = min(w_qr - 3.0 * mm, h_caixas - 4.5 * mm)
            self.c.drawImage(
                qr_img,
                x_qr + (w_qr - lado) / 2,
                y - h_caixas + 1.4 * mm,
                width=lado,
                height=lado,
                preserveAspectRatio=True,
                mask="auto",
            )

    # ── Orquestração de páginas ──────────────────────────────────────────────

    def _calcular_altura_topo_pagina1(self) -> float:
        # Calcula o Y exato onde começa a seção de itens na página 1 sem desenhar nada
        y = self.y_top
        y -= 15.5 * mm + 3.6 * mm  # canhoto + tracejado
        y -= 30.0 * mm + 6.8 * mm + 6.8 * mm + 1.4 * mm  # cabeçalho principal
        y -= 3.6 * mm + 3 * 6.6 * mm + 1.4 * mm  # destinatário

        dups = self.dados.get("duplicatas") or []
        fat = self.dados.get("fatura")
        if dups:
            linhas_dup = (min(len(dups), 8) + 3) // 4
            y -= 3.6 * mm + linhas_dup * 8.2 * mm + 1.4 * mm
        elif fat:
            y -= 3.6 * mm + 6.2 * mm + 1.4 * mm

        t = self.dados["totais"]
        y -= 3.6 * mm + 2 * 6.4 * mm
        if any(t[k] > 0 for k in ("v_fcp", "v_fcpst", "v_icms_uf_dest", "v_fcp_uf_dest")):
            y -= 6.4 * mm
        y -= 1.2 * mm
        if t.get("tem_ibscbs_tot"):
            y -= 3.6 * mm + 6.4 * mm
            if any(t[k] > 0 for k in ("v_ibs_mono", "v_cbs_mono", "v_ibs_mono_reten", "v_cbs_mono_reten")):
                y -= 6.4 * mm
            y -= 1.2 * mm
        if t.get("tem_issqn_tot"):
            y -= 3.6 * mm + 6.4 * mm + 1.2 * mm

        y -= 3.6 * mm + 3 * 6.4 * mm + 1.4 * mm  # transportador
        return y

    def _paginar_itens(self, itens_prep: list[dict[str, Any]], h_adic_p1: float) -> list[list[dict[str, Any]]]:
        y_itens_p1 = self._calcular_altura_topo_pagina1()
        h_disp_p1 = max(25.0 * mm, (y_itens_p1 - 3.6 * mm - 5.2 * mm) - (self.y_bottom + h_adic_p1 + 1.4 * mm))

        y_itens_p2 = self.y_top - (30.0 * mm + 6.8 * mm + 6.8 * mm + 1.4 * mm)
        h_disp_p2 = max(40.0 * mm, (y_itens_p2 - 3.6 * mm - 5.2 * mm) - self.y_bottom)

        if not itens_prep:
            return [[]]

        paginas: list[list[dict[str, Any]]] = []
        atual: list[dict[str, Any]] = []
        usado = 0.0
        limite = h_disp_p1

        for reg in itens_prep:
            if atual and (usado + reg["altura"] > limite):
                paginas.append(atual)
                atual = [reg]
                usado = reg["altura"]
                limite = h_disp_p2
            else:
                atual.append(reg)
                usado += reg["altura"]

        if atual:
            paginas.append(atual)
        return paginas

    def desenhar(self, bookmark_titulo: str | None = None, bookmark_chave: str | None = None) -> int:
        h_adic_p1 = 36.0 * mm
        itens_prep = self._preparar_linhas_itens()
        paginas_itens = self._paginar_itens(itens_prep, h_adic_p1)
        total_folhas = len(paginas_itens)

        for idx_pag, itens_pag in enumerate(paginas_itens, start=1):
            if idx_pag > 1:
                self.c.showPage()
            if idx_pag == 1 and bookmark_titulo and bookmark_chave:
                self.c.bookmarkPage(bookmark_chave)
                self.c.addOutlineEntry(bookmark_titulo, bookmark_chave, level=0, closed=False)

            if idx_pag == 1:
                y = self._desenhar_canhoto(self.y_top)
                y = self._desenhar_cabecalho_principal(y, idx_pag, total_folhas)
                y = self._desenhar_destinatario(y)
                y = self._desenhar_fatura_duplicatas(y)
                y = self._desenhar_calculo_imposto(y)
                y = self._desenhar_transportador(y)

                y_adic_topo = self.y_bottom + h_adic_p1
                self._desenhar_bloco_itens(y, y_adic_topo + 1.4 * mm, itens_pag)
                self._desenhar_dados_adicionais(y_adic_topo, h_adic_p1)
            else:
                y = self._desenhar_cabecalho_principal(self.y_top, idx_pag, total_folhas)
                self._desenhar_bloco_itens(y, self.y_bottom, itens_pag)

            self._marca_dagua_e_rodape()

        return total_folhas


def desenhar_danfe_no_canvas(
    canvas: Canvas,
    xml_original: str,
    *,
    situacao: str = "AUTORIZADA",
    eventos: list[dict[str, Any]] | None = None,
    bookmark_titulo: str | None = None,
    bookmark_chave: str | None = None,
) -> int:
    """Desenha um DANFE completo no canvas atual (usado no individual e no lote). Retorna nº de páginas."""
    dados = extrair_dados_danfe(xml_original)
    desenhista = _DesenhistaDANFE(canvas, dados, situacao=situacao, eventos=eventos)
    return desenhista.desenhar(bookmark_titulo=bookmark_titulo, bookmark_chave=bookmark_chave)


def gerar_danfe_pdf_bytes(
    xml_original: str,
    *,
    situacao: str = "AUTORIZADA",
    eventos: list[dict[str, Any]] | None = None,
) -> bytes:
    """Gera os bytes de um PDF A4 com o DANFE modelo 55 da NF-e."""
    buffer = BytesIO()
    dados = extrair_dados_danfe(xml_original)
    ide = dados["identificacao"]
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setTitle(f"DANFE NF-e {ide.get('numero') or ide.get('chave_acesso', '')}")
    canvas.setAuthor(RODAPE_SISTEMA)

    desenhista = _DesenhistaDANFE(canvas, dados, situacao=situacao, eventos=eventos)
    desenhista.desenhar()
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()
