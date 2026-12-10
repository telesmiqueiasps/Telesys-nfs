"""Gerador de DACTE modelo 57 (MOC CT-e 4.00 + NT 2026.002 IBS/CBS) em ReportLab."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from reportlab.graphics.barcode import code128
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from telesys_nfse.cte.parser_cte import extrair_dados_dacte
from telesys_nfse.pdf.danfe import (
    RODAPE_SISTEMA,
    _fmt_cep,
    _fmt_chave,
    _fmt_data_hora,
    _fmt_doc,
    _fmt_fone,
    _fmt_num,
    _quebrar_linhas,
    _truncar_texto,
)
from telesys_nfse.pdf.qrcode_util import gerar_qrcode_reader


class _DesenhistaDACTE:
    """Desenha um DACTE modelo 57 completo em A4 retrato no Canvas ReportLab."""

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

    # ── Primitivas ───────────────────────────────────────────────────────────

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
        tamanho_valor: float = 7.0,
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
            self.c.setFont("Helvetica", 4.5)
            self.c.drawString(x + 1.2 * mm, y_topo - 2.0 * mm, rotulo.upper())

        if valor:
            fonte = "Helvetica-Bold" if negrito else "Helvetica"
            self.c.setFillColor(self.cor_texto)
            self.c.setFont(fonte, tamanho_valor)
            txt = _truncar_texto(self.c, valor, fonte, tamanho_valor, w - 2.4 * mm)
            y_val = y + 1.3 * mm
            if alinhamento == "right":
                self.c.drawRightString(x + w - 1.2 * mm, y_val, txt)
            elif alinhamento == "center":
                self.c.drawCentredString(x + w / 2, y_val, txt)
            else:
                self.c.drawString(x + 1.2 * mm, y_val, txt)
        self.c.restoreState()

    def _faixa_titulo(self, y_topo: float, titulo: str) -> float:
        h = 3.8 * mm
        self.c.saveState()
        self.c.setFillColor(self.cor_titulo_bg)
        self.c.setStrokeColor(self.cor_borda)
        self.c.setLineWidth(0.55)
        self.c.rect(self.mx, y_topo - h, self.w, h, stroke=1, fill=1)
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 5.6)
        self.c.drawCentredString(self.mx + self.w / 2, y_topo - h + 1.1 * mm, titulo.upper())
        self.c.restoreState()
        return y_topo - h

    def _marca_dagua_e_rodape(self) -> None:
        ide = self.dados["identificacao"]
        texto_marca = ""
        cor_marca = colors.Color(0.82, 0.12, 0.12, alpha=0.18)
        if self.situacao == "CANCELADA":
            texto_marca = "CT-e CANCELADO"
        elif ide.get("tp_amb") == "2":
            texto_marca = "SEM VALOR FISCAL - HOMOLOGAÇÃO"
            cor_marca = colors.Color(0.35, 0.35, 0.35, alpha=0.18)

        if texto_marca:
            self.c.saveState()
            self.c.translate(self.pw / 2, self.ph / 2)
            self.c.rotate(38)
            self.c.setFillColor(cor_marca)
            self.c.setFont("Helvetica-Bold", 34 if len(texto_marca) < 20 else 24)
            self.c.drawCentredString(0, 0, texto_marca)
            self.c.restoreState()

        self.c.saveState()
        self.c.setFillColor(colors.HexColor("#64748b"))
        self.c.setFont("Helvetica", 5.6)
        self.c.drawRightString(self.mx + self.w, 4.2 * mm, RODAPE_SISTEMA)
        self.c.restoreState()

    # ── Blocos do DACTE ──────────────────────────────────────────────────────

    def _desenhar_canhoto(self, y_topo: float) -> float:
        ide = self.dados["identificacao"]
        h_faixa = 3.8 * mm
        h_corpo = 10.2 * mm
        w_dir = 30.0 * mm
        w_esq = self.w - w_dir

        self._caixa(
            self.mx,
            y_topo,
            self.w,
            h_faixa,
            valor="DECLARO QUE RECEBI OS VOLUMES DESTE CONHECIMENTO EM PERFEITO ESTADO PELO QUE DOU POR CUMPRIDO O PRESENTE CONTRATO DE TRANSPORTE",
            alinhamento="center",
            negrito=False,
            tamanho_valor=5.1,
        )
        y = y_topo - h_faixa

        w_nome = 58.0 * mm
        w_ass = 52.0 * mm
        w_datas = w_esq - w_nome - w_ass

        self._caixa(self.mx, y, w_nome, h_corpo / 2, rotulo="NOME")
        self._caixa(self.mx, y - h_corpo / 2, w_nome, h_corpo / 2, rotulo="RG")
        self._caixa(self.mx + w_nome, y, w_ass, h_corpo, rotulo="ASSINATURA / CARIMBO")
        self._caixa(self.mx + w_nome + w_ass, y, w_datas, h_corpo / 2, rotulo="TÉRMINO DA PRESTAÇÃO - DATA/HORA")
        self._caixa(
            self.mx + w_nome + w_ass,
            y - h_corpo / 2,
            w_datas,
            h_corpo / 2,
            rotulo="INÍCIO DA PRESTAÇÃO - DATA/HORA",
        )

        x_dir = self.mx + w_esq
        self._caixa(x_dir, y, w_dir, h_corpo)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 8.0)
        self.c.drawCentredString(x_dir + w_dir / 2, y - 3.3 * mm, "CT-E")
        self.c.setFont("Helvetica-Bold", 6.2)
        self.c.drawCentredString(x_dir + w_dir / 2, y - 6.4 * mm, f"Nº DOC. {ide.get('numero', '-')}")
        self.c.setFont("Helvetica", 6.0)
        self.c.drawCentredString(x_dir + w_dir / 2, y - 9.2 * mm, f"SÉRIE {ide.get('serie', '-')}")
        self.c.restoreState()

        y_trace = y - h_corpo - 1.5 * mm
        self.c.saveState()
        self.c.setStrokeColor(colors.HexColor("#64748b"))
        self.c.setLineWidth(0.5)
        self.c.setDash(2.5, 2.0)
        self.c.line(self.mx, y_trace, self.mx + self.w, y_trace)
        self.c.restoreState()
        return y_trace - 1.5 * mm

    def _desenhar_cabecalho(self, y_topo: float, folha: int, total_folhas: int) -> float:
        ide = self.dados["identificacao"]
        emit = self.dados["emitente"]
        qr_str = ide.get("qr_code", "")

        h_sup = 27.0 * mm
        w_emit = 82.0 * mm
        w_qr = 25.0 * mm if qr_str else 0.0
        w_dir = self.w - w_emit - w_qr

        # 1. Emitente (transportadora)
        self._caixa(self.mx, y_topo, w_emit, h_sup)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        y_t = y_topo - 4.5 * mm
        self.c.setFont("Helvetica-Bold", 8.2)
        for ln in _quebrar_linhas(self.c, emit.get("nome", ""), "Helvetica-Bold", 8.2, w_emit - 4.0 * mm)[:2]:
            self.c.drawCentredString(self.mx + w_emit / 2, y_t, ln)
            y_t -= 3.3 * mm

        end_p = [emit.get("logradouro", ""), emit.get("numero", ""), emit.get("complemento", "")]
        l1 = ", ".join(p for p in end_p if p)
        l2 = " - ".join(
            p
            for p in [
                emit.get("bairro", ""),
                _fmt_cep(emit.get("cep", "")),
                f"{emit.get('municipio', '')} - {emit.get('uf', '')}".strip(" -"),
            ]
            if p
        )
        l3 = f"Fone: {_fmt_fone(emit.get('fone', ''))}" if emit.get("fone") else ""
        l4 = f"CNPJ/CPF: {_fmt_doc(emit.get('documento', ''))}   IE: {emit.get('ie', '')}".strip()

        self.c.setFont("Helvetica", 6.2)
        for linha in (l1, l2, l3, l4):
            if not linha:
                continue
            for ln in _quebrar_linhas(self.c, linha, "Helvetica", 6.2, w_emit - 3.2 * mm)[:2]:
                if y_t >= (y_topo - h_sup + 1.6 * mm):
                    self.c.drawCentredString(self.mx + w_emit / 2, y_t, ln)
                    y_t -= 2.8 * mm
        self.c.restoreState()

        # 2. Centro/Direita: DACTE + MODAL / Modelo-Série-Número-Emissão / Código de Barras
        x_d = self.mx + w_emit
        h_r1 = 8.2 * mm
        h_r2 = 7.0 * mm
        h_r3 = h_sup - h_r1 - h_r2

        w_dacte = w_dir * 0.62
        w_modal = w_dir - w_dacte
        self._caixa(x_d, y_topo, w_dacte, h_r1)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 9.0)
        self.c.drawCentredString(x_d + w_dacte / 2, y_topo - 3.3 * mm, "DACTE")
        self.c.setFont("Helvetica", 5.2)
        self.c.drawCentredString(x_d + w_dacte / 2, y_topo - 6.4 * mm, "Documento Auxiliar do Conhecimento de Transporte Eletrônico")
        self.c.restoreState()

        self._caixa(
            x_d + w_dacte,
            y_topo,
            w_modal,
            h_r1,
            rotulo="MODAL",
            valor=ide.get("modal_nome", "Rodoviário"),
            alinhamento="center",
            tamanho_valor=7.5,
        )

        # Linha Modelo / Série / Número / FL / Emissão
        y_r2 = y_topo - h_r1
        cols_m = [
            ("MODELO", ide.get("modelo", "57"), 11.0 * mm),
            ("SÉRIE", ide.get("serie", ""), 11.0 * mm),
            ("NÚMERO", ide.get("numero", ""), 18.0 * mm),
            ("FL", f"{folha}/{total_folhas}", 10.0 * mm),
            ("DATA E HORA DE EMISSÃO", _fmt_data_hora(ide.get("dh_emi", "")), w_dir - 50.0 * mm),
        ]
        xc = x_d
        for rot, val, wc in cols_m:
            self._caixa(xc, y_r2, wc, h_r2, rotulo=rot, valor=val, alinhamento="center", tamanho_valor=6.5)
            xc += wc

        # Código de barras Code128C
        y_r3 = y_r2 - h_r2
        self._caixa(x_d, y_r3, w_dir, h_r3)
        chave_limpa = "".join(ch for ch in ide.get("chave_acesso", "") if ch.isalnum())
        if len(chave_limpa) == 44:
            bc = code128.Code128(chave_limpa, barHeight=9.2 * mm, barWidth=0.72, quiet=False)
            larg_disp = w_dir - 4.0 * mm
            if bc.width > larg_disp:
                bc = code128.Code128(chave_limpa, barHeight=9.2 * mm, barWidth=0.72 * (larg_disp / bc.width), quiet=False)
            bc.drawOn(self.c, x_d + (w_dir - bc.width) / 2, y_r3 - h_r3 + 1.3 * mm)

        # 3. QR Code (quando presente no XML)
        if qr_str:
            x_qr = x_d + w_dir
            self._caixa(x_qr, y_topo, w_qr, h_sup, rotulo="QR CODE")
            qr_img = gerar_qrcode_reader(qr_str)
            lado = min(w_qr - 2.6 * mm, h_sup - 4.2 * mm)
            self.c.drawImage(
                qr_img,
                x_qr + (w_qr - lado) / 2,
                y_topo - h_sup + 1.2 * mm,
                width=lado,
                height=lado,
                preserveAspectRatio=True,
                mask="auto",
            )

        # Faixa abaixo: Tipo CT-e / Tipo Serviço / Tomador | Chave + Consulta
        y = y_topo - h_sup
        h_faixa = 12.6 * mm
        w_e1 = 41.0 * mm
        w_e2 = 41.0 * mm
        w_ch = self.w - w_e1 - w_e2

        self._caixa(self.mx, y, w_e1, h_faixa / 2, rotulo="TIPO DO CT-E", valor=ide.get("tp_cte_nome", ""), alinhamento="center", tamanho_valor=6.7)
        self._caixa(self.mx + w_e1, y, w_e2, h_faixa / 2, rotulo="TIPO DO SERVIÇO", valor=ide.get("tp_serv_nome", ""), alinhamento="center", tamanho_valor=6.7)
        self._caixa(
            self.mx,
            y - h_faixa / 2,
            w_e1 + w_e2,
            h_faixa / 2,
            rotulo="TOMADOR DO SERVIÇO",
            valor=ide.get("toma_label", ""),
            alinhamento="center",
            tamanho_valor=6.7,
        )

        self._caixa(
            self.mx + w_e1 + w_e2,
            y,
            w_ch,
            h_faixa / 2,
            rotulo="CHAVE DE ACESSO",
            valor=_fmt_chave(chave_limpa),
            alinhamento="center",
            tamanho_valor=6.5,
        )
        self._caixa(
            self.mx + w_e1 + w_e2,
            y - h_faixa / 2,
            w_ch,
            h_faixa / 2,
            valor="Consulta de autenticidade no portal nacional do CT-e: www.cte.fazenda.gov.br ou na SEFAZ Autorizadora",
            alinhamento="center",
            negrito=False,
            tamanho_valor=5.3,
        )

        # CFOP / Natureza + Protocolo
        y -= h_faixa
        h_l = 6.2 * mm
        prot_txt = ""
        if ide.get("protocolo"):
            dh_p = _fmt_data_hora(ide.get("dh_recbto", ""))
            prot_txt = f"{ide['protocolo']} - {dh_p}" if dh_p else ide["protocolo"]
        self._caixa(
            self.mx,
            y,
            w_e1 + w_e2,
            h_l,
            rotulo="CFOP - NATUREZA DA PRESTAÇÃO",
            valor=f"{ide.get('cfop', '')} - {ide.get('nat_op', '')}".strip(" -"),
            tamanho_valor=6.4,
        )
        self._caixa(
            self.mx + w_e1 + w_e2,
            y,
            w_ch,
            h_l,
            rotulo="PROTOCOLO DE AUTORIZAÇÃO DE USO",
            valor=prot_txt,
            alinhamento="center",
            tamanho_valor=6.7,
        )

        # Início / Término da prestação
        y -= h_l
        w_met = self.w / 2
        ini_txt = f"{ide.get('mun_inicio', '')} - {ide.get('uf_inicio', '')}".strip(" -")
        fim_txt = f"{ide.get('mun_fim', '')} - {ide.get('uf_fim', '')}".strip(" -")
        self._caixa(self.mx, y, w_met, h_l, rotulo="INÍCIO DA PRESTAÇÃO", valor=ini_txt, tamanho_valor=6.8)
        self._caixa(self.mx + w_met, y, w_met, h_l, rotulo="TÉRMINO DA PRESTAÇÃO", valor=fim_txt, tamanho_valor=6.8)

        return y - h_l - 1.0 * mm

    def _desenhar_quadro_ator(self, x: float, y_topo: float, w: float, h: float, titulo: str, ator: dict) -> None:
        self._caixa(x, y_topo, w, h)
        self.c.saveState()
        y = y_topo - 2.6 * mm
        step = 2.65 * mm

        def _linha(lbl: str, val: str, x_off: float = 1.2 * mm, max_w: float | None = None, bold: bool = True) -> None:
            mw = max_w if max_w is not None else (w - x_off - 1.2 * mm)
            self.c.setFillColor(self.cor_label)
            self.c.setFont("Helvetica", 4.6)
            self.c.drawString(x + x_off, y, lbl)
            lw = self.c.stringWidth(lbl + " ", "Helvetica", 4.6)
            fonte = "Helvetica-Bold" if bold else "Helvetica"
            self.c.setFillColor(self.cor_texto)
            self.c.setFont(fonte, 5.8)
            txt = _truncar_texto(self.c, val or "", fonte, 5.8, max(8.0 * mm, mw - lw))
            self.c.drawString(x + x_off + lw, y, txt)

        _linha(titulo, ator.get("nome", ""))
        y -= step
        end_p = [ator.get("logradouro", ""), ator.get("numero", ""), ator.get("complemento", ""), ator.get("bairro", "")]
        _linha("ENDEREÇO", ", ".join(p for p in end_p if p), bold=False)
        y -= step
        mun_uf = f"{ator.get('municipio', '')} - {ator.get('uf', '')}".strip(" -")
        _linha("MUNICÍPIO", mun_uf, max_w=w * 0.68)
        _linha("CEP", _fmt_cep(ator.get("cep", "")), x_off=w * 0.70, max_w=w * 0.28)
        y -= step
        _linha("CNPJ/CPF", _fmt_doc(ator.get("documento", "")), max_w=w * 0.50)
        _linha("IE", ator.get("ie", ""), x_off=w * 0.52, max_w=w * 0.46)
        y -= step
        _linha("PAÍS", ator.get("pais", ""), max_w=w * 0.50, bold=False)
        _linha("FONE", _fmt_fone(ator.get("fone", "")), x_off=w * 0.52, max_w=w * 0.46, bold=False)
        self.c.restoreState()

    def _desenhar_atores(self, y_topo: float) -> float:
        w_met = self.w / 2
        h_ator = 14.2 * mm
        self._desenhar_quadro_ator(self.mx, y_topo, w_met, h_ator, "REMETENTE", self.dados["remetente"])
        self._desenhar_quadro_ator(self.mx + w_met, y_topo, w_met, h_ator, "DESTINATÁRIO", self.dados["destinatario"])
        y = y_topo - h_ator

        # Só desenha Expedidor/Recebedor se algum existir (economiza espaço para IBS/CBS e documentos!)
        exp = self.dados["expedidor"]
        rec = self.dados["recebedor"]
        if exp.get("nome") or rec.get("nome"):
            self._desenhar_quadro_ator(self.mx, y, w_met, h_ator, "EXPEDIDOR", exp)
            self._desenhar_quadro_ator(self.mx + w_met, y, w_met, h_ator, "RECEBEDOR", rec)
            y -= h_ator

        # Tomador do Serviço (faixa compacta)
        toma = self.dados["tomador"]
        h_toma = 9.0 * mm
        self._caixa(self.mx, y, self.w, h_toma)
        self.c.saveState()
        self.c.setFillColor(self.cor_label)
        self.c.setFont("Helvetica", 4.6)
        self.c.drawString(self.mx + 1.2 * mm, y - 2.5 * mm, "TOMADOR DO SERVIÇO:")
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica-Bold", 6.0)
        self.c.drawString(
            self.mx + 22.0 * mm,
            y - 2.5 * mm,
            _truncar_texto(self.c, toma.get("nome", ""), "Helvetica-Bold", 6.0, 96.0 * mm),
        )
        self.c.setFont("Helvetica", 5.8)
        self.c.drawString(
            self.mx + 120.0 * mm,
            y - 2.5 * mm,
            f"MUNICÍPIO: {toma.get('municipio', '')} - {toma.get('uf', '')}   CEP: {_fmt_cep(toma.get('cep', ''))}",
        )
        end_t = ", ".join(p for p in [toma.get("logradouro", ""), toma.get("numero", ""), toma.get("bairro", "")] if p)
        self.c.drawString(
            self.mx + 1.2 * mm,
            y - 5.3 * mm,
            _truncar_texto(self.c, f"ENDEREÇO: {end_t}", "Helvetica", 5.8, self.w - 2.4 * mm),
        )
        self.c.drawString(
            self.mx + 1.2 * mm,
            y - 7.9 * mm,
            f"CNPJ/CPF: {_fmt_doc(toma.get('documento', ''))}     IE: {toma.get('ie', '')}     PAÍS: {toma.get('pais', '')}",
        )
        self.c.restoreState()
        return y - h_toma - 1.0 * mm

    def _desenhar_carga_e_prestacao(self, y_topo: float) -> float:
        carga = self.dados["carga"]
        prest = self.dados["prestacao"]
        h = 6.2 * mm

        # Carga linha 1
        w1 = 96.0 * mm
        w2 = 54.0 * mm
        w3 = self.w - w1 - w2
        self._caixa(self.mx, y_topo, w1, h, rotulo="PRODUTO PREDOMINANTE", valor=carga.get("pro_pred", ""), tamanho_valor=6.7)
        self._caixa(self.mx + w1, y_topo, w2, h, rotulo="OUTRAS CARACTERÍSTICAS DA CARGA", valor=carga.get("x_out_cat", ""), tamanho_valor=6.4)
        self._caixa(
            self.mx + w1 + w2,
            y_topo,
            w3,
            h,
            rotulo="VALOR TOTAL DA MERCADORIA",
            valor=_fmt_num(carga.get("v_carga", 0.0)),
            alinhamento="right",
            tamanho_valor=6.9,
        )
        y = y_topo - h

        # Medidas da carga (até 4 colunas)
        meds = carga.get("medidas") or []
        w_m = self.w / 4
        for i in range(4):
            txt = ""
            if i < len(meds):
                m = meds[i]
                txt = f"{m['tipo_medida']}: {_fmt_num(m['quantidade'], 3)} {m['unidade']}".strip()
            self._caixa(self.mx + i * w_m, y, w_m, h, rotulo="TP MED / UN. MED / QTD", valor=txt, tamanho_valor=6.1)
        y -= h + 1.0 * mm

        # Componentes do valor da prestação
        y = self._faixa_titulo(y, "COMPONENTES DO VALOR DA PRESTAÇÃO DO SERVIÇO")
        h_comp = 14.0 * mm
        w_tot = 38.0 * mm
        w_grid = self.w - w_tot
        w_col = w_grid / 3

        comps = prest.get("componentes") or []
        for col in range(3):
            xc = self.mx + col * w_col
            self._caixa(xc, y, w_col, h_comp)
            self.c.saveState()
            self.c.setFillColor(self.cor_label)
            self.c.setFont("Helvetica", 4.6)
            self.c.drawString(xc + 1.2 * mm, y - 2.1 * mm, "NOME")
            self.c.drawRightString(xc + w_col - 1.2 * mm, y - 2.1 * mm, "VALOR")
            self.c.setFillColor(self.cor_texto)
            self.c.setFont("Helvetica", 5.9)
            yc = y - 4.7 * mm
            for item in comps[col * 4 : (col + 1) * 4]:
                self.c.drawString(xc + 1.2 * mm, yc, _truncar_texto(self.c, item["nome"], "Helvetica", 5.9, w_col - 16 * mm))
                self.c.drawRightString(xc + w_col - 1.2 * mm, yc, _fmt_num(item["valor"]))
                yc -= 2.3 * mm
            self.c.restoreState()

        self._caixa(
            self.mx + w_grid,
            y,
            w_tot,
            h_comp / 2,
            rotulo="VALOR TOTAL DO SERVIÇO",
            valor=_fmt_num(prest.get("v_tprest", 0.0)),
            alinhamento="right",
            tamanho_valor=7.5,
            preenchimento=self.cor_titulo_bg,
        )
        self._caixa(
            self.mx + w_grid,
            y - h_comp / 2,
            w_tot,
            h_comp / 2,
            rotulo="VALOR A RECEBER",
            valor=_fmt_num(prest.get("v_rec", 0.0)),
            alinhamento="right",
            tamanho_valor=7.5,
            preenchimento=self.cor_titulo_bg,
        )
        return y - h_comp - 1.0 * mm

    def _desenhar_impostos(self, y_topo: float) -> float:
        imp = self.dados["impostos"]
        y = self._faixa_titulo(y_topo, "INFORMAÇÕES RELATIVAS AO IMPOSTO")
        h = 6.2 * mm

        cols = [
            ("SITUAÇÃO TRIBUTÁRIA", imp.get("cst_icms_desc", ""), 58.0 * mm, "left"),
            ("BASE DE CÁLCULO", _fmt_num(imp.get("v_bc", 0.0)), 28.0 * mm, "right"),
            ("ALÍQ. ICMS (%)", _fmt_num(imp.get("p_icms")) if imp.get("p_icms") is not None else "", 24.0 * mm, "right"),
            ("VALOR ICMS", _fmt_num(imp.get("v_icms", 0.0)), 28.0 * mm, "right"),
            ("% RED. BC ICMS", _fmt_num(imp.get("p_red_bc")) if imp.get("p_red_bc") is not None else "", 28.0 * mm, "right"),
            ("ICMS ST", _fmt_num(imp.get("v_icms_st", 0.0)) if imp.get("v_icms_st") else "", self.w - 166.0 * mm, "right"),
        ]
        x = self.mx
        for rot, val, wc, alin in cols:
            self._caixa(x, y, wc, h, rotulo=rot, valor=val, alinhamento=alin, tamanho_valor=6.5)
            x += wc
        y -= h

        # Bloco IBS / CBS (NT 2026.002) — exibido quando presente no XML
        if imp.get("tem_ibscbs"):
            y -= 0.8 * mm
            y = self._faixa_titulo(y, "TRIBUTAÇÃO IBS / CBS (REFORMA TRIBUTÁRIA — NT 2026.002)")
            cols_rtc = [
                ("CST / cClassTrib", f"{imp.get('ibscbs_cst', '')} / {imp.get('ibscbs_c_class_trib', '')}".strip(" /"), 34.0 * mm, "center"),
                ("BASE CÁLC. IBS/CBS", _fmt_num(imp.get("ibscbs_v_bc", 0.0)), 32.0 * mm, "right"),
                ("IBS UF", f"{_fmt_num(imp.get('v_ibs_uf', 0.0))} ({_fmt_num(imp.get('p_ibs_uf') or 0)}%)", 34.0 * mm, "right"),
                ("IBS MUNICÍPIO", f"{_fmt_num(imp.get('v_ibs_mun', 0.0))} ({_fmt_num(imp.get('p_ibs_mun') or 0)}%)", 34.0 * mm, "right"),
                ("TOTAL IBS", _fmt_num(imp.get("v_ibs", 0.0)), 30.0 * mm, "right"),
                ("CBS", f"{_fmt_num(imp.get('v_cbs', 0.0))} ({_fmt_num(imp.get('p_cbs') or 0)}%)", self.w - 164.0 * mm, "right"),
            ]
            x = self.mx
            for rot, val, wc, alin in cols_rtc:
                self._caixa(x, y, wc, h, rotulo=rot, valor=val, alinhamento=alin, tamanho_valor=6.3)
                x += wc
            y -= h

        return y - 1.0 * mm

    def _desenhar_documentos_originarios(
        self,
        y_topo: float,
        y_limite_inf: float,
        docs_pag: list[dict[str, Any]],
    ) -> None:
        y = self._faixa_titulo(y_topo, "DOCUMENTOS ORIGINÁRIOS")
        h_area = max(12.0 * mm, y - y_limite_inf)
        self._caixa(self.mx, y, self.w, h_area)

        w_met = self.w / 2
        self.c.saveState()
        self.c.setStrokeColor(self.cor_borda)
        self.c.setLineWidth(0.45)
        self.c.line(self.mx + w_met, y, self.mx + w_met, y - h_area)

        # Cabeçalho das 2 metades
        self.c.setFillColor(self.cor_label)
        self.c.setFont("Helvetica-Bold", 4.8)
        for col in range(2):
            xc = self.mx + col * w_met
            self.c.drawString(xc + 1.2 * mm, y - 2.6 * mm, "TIPO")
            self.c.drawString(xc + 11.0 * mm, y - 2.6 * mm, "CNPJ / CHAVE DE ACESSO")
            self.c.drawRightString(xc + w_met - 1.2 * mm, y - 2.6 * mm, "SÉRIE / Nº DOC.")

        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica", 5.5)
        linhas_por_col = max(1, int((h_area - 4.2 * mm) / (2.7 * mm)))
        for idx, doc in enumerate(docs_pag):
            col = idx // linhas_por_col
            if col >= 2:
                break
            row = idx % linhas_por_col
            xc = self.mx + col * w_met
            yr = y - 5.4 * mm - row * 2.7 * mm
            self.c.drawString(xc + 1.2 * mm, yr, doc.get("tipo", ""))
            self.c.drawString(
                xc + 11.0 * mm,
                yr,
                _truncar_texto(self.c, doc.get("chave_ou_cnpj", ""), "Helvetica", 5.5, w_met - 34.0 * mm),
            )
            self.c.drawRightString(xc + w_met - 1.2 * mm, yr, doc.get("serie_num", ""))
        self.c.restoreState()

    def _desenhar_rodape_dacte(self, y_topo: float) -> None:
        ide = self.dados["identificacao"]
        modal_info = self.dados["modal_info"]

        # Observações
        y = self._faixa_titulo(y_topo, "OBSERVAÇÕES")
        h_obs = 18.0 * mm
        self._caixa(self.mx, y, self.w, h_obs)

        blocos = list(self.dados.get("observacoes") or [])
        for ev in self.eventos:
            partes = [f"Evento {ev.get('tp_evento', '')} ({ev.get('descricao') or 'Evento CT-e'})"]
            if ev.get("protocolo"):
                partes.append(f"Prot.: {ev['protocolo']}")
            if ev.get("justificativa"):
                partes.append(ev["justificativa"])
            blocos.append(" - ".join(partes))

        texto_obs = "\n".join(blocos)
        linhas = _quebrar_linhas(self.c, texto_obs, "Helvetica", 5.5, self.w - 2.8 * mm)
        self.c.saveState()
        self.c.setFillColor(self.cor_texto)
        self.c.setFont("Helvetica", 5.5)
        yl = y - 2.6 * mm
        for ln in linhas[:7]:
            self.c.drawString(self.mx + 1.4 * mm, yl, ln)
            yl -= 2.25 * mm
        self.c.restoreState()
        y -= h_obs + 1.0 * mm

        # Dados específicos do modal
        titulo_modal = f"DADOS ESPECÍFICOS DO MODAL {ide.get('modal_nome', 'RODOVIÁRIO').upper()}"
        y = self._faixa_titulo(y, titulo_modal)
        h_mod = 7.0 * mm
        w_rntrc = 48.0 * mm
        w_ciot = 36.0 * mm
        w_prev = 36.0 * mm
        w_av = self.w - w_rntrc - w_ciot - w_prev
        self._caixa(self.mx, y, w_rntrc, h_mod, rotulo="RNTRC DA EMPRESA", valor=modal_info.get("rntrc", ""))
        self._caixa(self.mx + w_rntrc, y, w_ciot, h_mod, rotulo="CIOT", valor=modal_info.get("ciot", ""))
        self._caixa(self.mx + w_rntrc + w_ciot, y, w_prev, h_mod, rotulo="DATA PREVISTA DE ENTREGA", valor=modal_info.get("d_prev", ""))
        self._caixa(
            self.mx + w_rntrc + w_ciot + w_prev,
            y,
            w_av,
            h_mod,
            valor="ESTE CONHECIMENTO DE TRANSPORTE ATENDE À LEGISLAÇÃO VIGENTE",
            alinhamento="center",
            negrito=False,
            tamanho_valor=5.3,
        )
        y -= h_mod + 1.0 * mm

        # Uso exclusivo do emissor / Reservado ao Fisco
        h_fim = max(9.0 * mm, y - self.y_bottom)
        w_em = self.w * 0.68
        self._caixa(self.mx, y, w_em, h_fim, rotulo="USO EXCLUSIVO DO EMISSOR DO CT-E")
        self._caixa(self.mx + w_em, y, self.w - w_em, h_fim, rotulo="RESERVADO AO FISCO")

    def desenhar(self, bookmark_titulo: str | None = None, bookmark_chave: str | None = None) -> int:
        docs = self.dados.get("documentos") or []
        h_rodape_bloco = 3.8 * mm + 18.0 * mm + 1.0 * mm + 3.8 * mm + 7.0 * mm + 1.0 * mm + 10.5 * mm
        # Capacidade estimada de documentos na página 1 (2 colunas x ~16 linhas = 32 docs)
        cap_p1 = 30
        cap_p2 = 120

        paginas_docs: list[list[dict[str, Any]]] = []
        if len(docs) <= cap_p1:
            paginas_docs.append(docs)
        else:
            paginas_docs.append(docs[:cap_p1])
            resto = docs[cap_p1:]
            while resto:
                paginas_docs.append(resto[:cap_p2])
                resto = resto[cap_p2:]

        total_folhas = len(paginas_docs)
        for idx_pag, docs_pag in enumerate(paginas_docs, start=1):
            if idx_pag > 1:
                self.c.showPage()
            if idx_pag == 1 and bookmark_titulo and bookmark_chave:
                self.c.bookmarkPage(bookmark_chave)
                self.c.addOutlineEntry(bookmark_titulo, bookmark_chave, level=0, closed=False)

            if idx_pag == 1:
                y = self._desenhar_canhoto(self.y_top)
                y = self._desenhar_cabecalho(y, idx_pag, total_folhas)
                y = self._desenhar_atores(y)
                y = self._desenhar_carga_e_prestacao(y)
                y = self._desenhar_impostos(y)

                y_rodape_topo = self.y_bottom + h_rodape_bloco
                self._desenhar_documentos_originarios(y, y_rodape_topo + 1.0 * mm, docs_pag)
                self._desenhar_rodape_dacte(y_rodape_topo)
            else:
                y = self._desenhar_cabecalho(self.y_top, idx_pag, total_folhas)
                self._desenhar_documentos_originarios(y, self.y_bottom, docs_pag)

            self._marca_dagua_e_rodape()

        return total_folhas


def desenhar_dacte_no_canvas(
    canvas: Canvas,
    xml_original: str,
    *,
    situacao: str = "AUTORIZADA",
    eventos: list[dict[str, Any]] | None = None,
    bookmark_titulo: str | None = None,
    bookmark_chave: str | None = None,
) -> int:
    """Desenha um DACTE modelo 57 no canvas (individual e lote). Retorna nº de páginas."""
    dados = extrair_dados_dacte(xml_original)
    desenhista = _DesenhistaDACTE(canvas, dados, situacao=situacao, eventos=eventos)
    return desenhista.desenhar(bookmark_titulo=bookmark_titulo, bookmark_chave=bookmark_chave)


def gerar_dacte_pdf_bytes(
    xml_original: str,
    *,
    situacao: str = "AUTORIZADA",
    eventos: list[dict[str, Any]] | None = None,
) -> bytes:
    """Gera os bytes de um PDF A4 com o DACTE modelo 57."""
    buffer = BytesIO()
    dados = extrair_dados_dacte(xml_original)
    ide = dados["identificacao"]
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setTitle(f"DACTE CT-e {ide.get('numero') or ide.get('chave_acesso', '')}")
    canvas.setAuthor(RODAPE_SISTEMA)

    desenhista = _DesenhistaDACTE(canvas, dados, situacao=situacao, eventos=eventos)
    desenhista.desenhar()
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()
