/**
 * Tela de Notas: régua mensal real com troca de ano, busca unificada, "Mais filtros",
 * botão dinâmico "Baixar X notas em um PDF", estados de carregamento/vazio/erro e modais.
 */

(() => {
  const NOMES_MESES = [
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
  ];
  const SIGLAS_MESES = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];

  const agora = new Date();
  const estado = {
    tipo_doc: "NFSE", // NFSE | NFE
    ano: agora.getFullYear(),
    mes: agora.getMonth() + 1, // 1..12 ou null (ano todo)
    inicializado: false,
    ordenar_por: "competencia",
    direcao: "desc",
    pagina: 1,
    por_pagina: 25,
    total_paginas: 1,
    total_registros: 0,
    selecionados: new Set(),
    itensPagina: [],
    resumoAnual: null,
    debounceBusca: null,
  };

  function formatarNumeroBR(valor) {
    return Number(valor || 0).toLocaleString("pt-BR", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function formatarMoeda(valor) {
    return `R$ ${formatarNumeroBR(valor)}`;
  }

  function formatarDataDiaMes(iso) {
    if (!iso) return "-";
    const p = String(iso).slice(0, 10).split("-");
    if (p.length === 3) return `${p[2]}/${p[1]}`;
    return iso;
  }

  function formatarDataCompleta(iso) {
    if (!iso) return "-";
    const p = String(iso).slice(0, 10).split("-");
    if (p.length === 3) return `${p[2]}/${p[1]}/${p[0]}`;
    return iso;
  }

  function escaparHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mostrarAlertaNotas(msg, tipo = "info") {
    const el = document.getElementById("alerta-notas");
    if (!el) return;
    el.className = `alerta visivel alerta-${tipo}`;
    el.textContent = msg;
  }

  function ocultarAlertaNotas() {
    const el = document.getElementById("alerta-notas");
    if (!el) return;
    el.className = "alerta";
    el.textContent = "";
  }

  function obterMesAnoAtual() {
    if (!estado.mes) return "";
    return `${String(estado.ano).padStart(4, "0")}-${String(estado.mes).padStart(2, "0")}`;
  }

  function atualizarTituloEBotoes() {
    const h1 = document.getElementById("notas-titulo");
    const dtIni = document.getElementById("f-data-inicio").value;
    const dtFim = document.getElementById("f-data-fim").value;

    if (dtIni || dtFim) {
      h1.textContent = "Período personalizado";
    } else if (estado.mes) {
      h1.textContent = `${NOMES_MESES[estado.mes - 1]} de ${estado.ano}`;
    } else {
      h1.textContent = `Notas de ${estado.ano}`;
    }

    const btn = document.getElementById("btn-baixar-lote-principal");
    const qtdSel = estado.selecionados.size;
    const qtdTotal = estado.total_registros;

    if (qtdSel > 0) {
      btn.disabled = false;
      btn.textContent = qtdSel === 1 ? "Baixar 1 nota em um PDF" : `Baixar ${qtdSel} notas em um PDF`;
    } else if (qtdTotal > 0) {
      btn.disabled = false;
      btn.textContent = qtdTotal === 1 ? "Baixar 1 nota em um PDF" : `Baixar as ${qtdTotal} notas em um PDF`;
    } else {
      btn.disabled = true;
      btn.textContent = "Nenhuma nota para baixar";
    }

    const infoSel = document.getElementById("info-selecao-rodape");
    const btnLimparSel = document.getElementById("btn-limpar-selecao");
    if (qtdSel > 0) {
      infoSel.textContent = `${qtdSel} nota(s) selecionada(s)`;
      btnLimparSel.style.display = "inline-block";
    } else {
      infoSel.textContent = `${qtdTotal} nota(s) no filtro atual`;
      btnLimparSel.style.display = "none";
    }

    const chkTodos = document.getElementById("chk-selecionar-pagina");
    if (estado.itensPagina.length > 0) {
      chkTodos.checked = estado.itensPagina.every((item) => estado.selecionados.has(item.id));
    } else {
      chkTodos.checked = false;
    }
  }

  function ehNFe() {
    return estado.tipo_doc === "NFE";
  }

  function ehCTe() {
    return estado.tipo_doc === "CTE";
  }

  function atualizarCabecalhosTipoDoc() {
    const selSit = document.getElementById("f-situacao");
    const boxCte = document.getElementById("filtros-cte-extra");
    if (boxCte) boxCte.style.display = ehCTe() ? "grid" : "none";
    const btnAtualizarPasta = document.getElementById("btn-notas-atualizar-pasta");
    if (btnAtualizarPasta) {
      btnAtualizarPasta.style.display = ehNFe() || ehCTe() ? "inline-block" : "none";
      btnAtualizarPasta.textContent = ehCTe() ? "Atualizar CT-e" : "Atualizar NF-e";
    }

    if (ehCTe()) {
      selSit.innerHTML = `
        <option value="">Todas as situações</option>
        <option value="AUTORIZADA">Autorizados</option>
        <option value="CANCELADA">Cancelados</option>
      `;
      document.getElementById("th-col-data").setAttribute("data-ordem", "data_emissao");
      document.getElementById("th-col-parte").textContent = "Transportadora / Papel";
      document.getElementById("th-col-parte").setAttribute("data-ordem", "emitente");
      document.getElementById("th-col-local").textContent = "Rota (UF)";
      document.getElementById("th-col-local").setAttribute("data-ordem", "data_emissao");
      document.getElementById("th-col-imp1").textContent = "Prestação (R$)";
      document.getElementById("th-col-imp2").textContent = "ICMS (R$)";
      document.getElementById("th-col-total").textContent = "A Receber (R$)";
      document.getElementById("th-col-total").setAttribute("data-ordem", "valor_liquido");
    } else if (ehNFe()) {
      selSit.innerHTML = `
        <option value="">Todas as situações</option>
        <option value="COMPLETO">XML completo</option>
        <option value="RESUMO">Só resumo</option>
        <option value="AUTORIZADA">Autorizadas</option>
        <option value="CANCELADA">Canceladas</option>
        <option value="DENEGADA">Denegadas</option>
      `;
      document.getElementById("th-col-data").setAttribute("data-ordem", "data_emissao");
      document.getElementById("th-col-parte").textContent = "Emitente";
      document.getElementById("th-col-parte").setAttribute("data-ordem", "nome_emitente");
      document.getElementById("th-col-local").textContent = "UF";
      document.getElementById("th-col-local").setAttribute("data-ordem", "uf_emitente");
      document.getElementById("th-col-imp1").textContent = "ICMS (R$)";
      document.getElementById("th-col-imp2").textContent = "IPI (R$)";
      document.getElementById("th-col-total").textContent = "Total (R$)";
      document.getElementById("th-col-total").setAttribute("data-ordem", "valor_total");
    } else {
      selSit.innerHTML = `
        <option value="">Todas as situações</option>
        <option value="ATIVA">Ativas</option>
        <option value="CANCELADA">Canceladas</option>
        <option value="SUBSTITUIDA">Substituídas</option>
        <option value="BLOQUEADA">Bloqueadas</option>
      `;
      document.getElementById("th-col-data").setAttribute("data-ordem", "competencia");
      document.getElementById("th-col-parte").textContent = "Prestador";
      document.getElementById("th-col-parte").setAttribute("data-ordem", "nome_prestador");
      document.getElementById("th-col-local").textContent = "Município";
      document.getElementById("th-col-local").setAttribute("data-ordem", "municipio");
      document.getElementById("th-col-imp1").textContent = "ISS (R$)";
      document.getElementById("th-col-imp2").textContent = "Retido (R$)";
      document.getElementById("th-col-total").textContent = "Líquido (R$)";
      document.getElementById("th-col-total").setAttribute("data-ordem", "valor_liquido");
    }
  }

  function montarQueryParams(incluirPaginacao = true) {
    const params = new URLSearchParams();
    const amb = ehCTe()
      ? (window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao")
      : ehNFe()
        ? (window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao")
        : (window.TelesysApp ? window.TelesysApp.obterAmbienteAtivo() : "producao_restrita");
    params.set("ambiente", amb);
    if (!ehCTe()) params.set("visao", document.getElementById("f-visao").value);
    if (!ehNFe() && !ehCTe()) params.set("tipo_data", document.getElementById("f-tipo-data").value);
    params.set("ordenar_por", estado.ordenar_por);
    params.set("direcao", estado.direcao);

    if (ehCTe()) {
      const papel = document.getElementById("f-cte-papel")?.value;
      const tp = document.getElementById("f-cte-tipo")?.value;
      const mod = document.getElementById("f-cte-modal")?.value;
      const ufi = document.getElementById("f-cte-uf-ini")?.value?.trim();
      const uff = document.getElementById("f-cte-uf-fim")?.value?.trim();
      if (papel) params.set("papel_empresa", papel);
      if (tp) params.set("tp_cte", tp);
      if (mod) params.set("modal", mod);
      if (ufi) params.set("uf_inicio", ufi);
      if (uff) params.set("uf_fim", uff);
    }

    const dtIni = document.getElementById("f-data-inicio").value;
    const dtFim = document.getElementById("f-data-fim").value;
    if (dtIni || dtFim) {
      if (dtIni) params.set("data_inicio", dtIni);
      if (dtFim) params.set("data_fim", dtFim);
    } else if (estado.mes) {
      params.set("mes_ano", obterMesAnoAtual());
    } else {
      params.set("data_inicio", `${estado.ano}-01-01`);
      params.set("data_fim", `${estado.ano}-12-31`);
    }

    const busca = document.getElementById("f-busca").value.trim();
    if (busca) params.set("busca", busca);

    const situacao = document.getElementById("f-situacao").value;
    if (situacao) params.set("situacao", situacao);

    const mun = document.getElementById("f-municipio").value.trim();
    if (mun) params.set("municipio", mun);

    const vMin = document.getElementById("f-valor-min").value.trim();
    if (vMin) params.set("valor_min", vMin);

    const vMax = document.getElementById("f-valor-max").value.trim();
    if (vMax) params.set("valor_max", vMax);

    const issRet = document.getElementById("f-iss-retido").value;
    if (issRet && issRet !== "todos") params.set("iss_retido", issRet);

    if (incluirPaginacao) {
      params.set("pagina", String(estado.pagina));
      params.set("por_pagina", String(estado.por_pagina));
    }
    return params.toString();
  }

  function renderizarRegua(resumo) {
    const container = document.getElementById("notas-regua");
    if (!container || !resumo) return;

    const meses = resumo.meses || [];
    const valorMes = (m) => Number(m.valor_servicos ?? m.valor_total ?? 0);
    const maxValor = Math.max(...meses.map(valorMes), 0);
    const maxQtd = Math.max(...meses.map((m) => m.quantidade), 0);

    let html = `
      <div class="ano-controle">
        <button type="button" id="btn-ano-anterior" aria-label="Ano anterior">‹</button>
        <span title="Clique para ver o ano inteiro" id="btn-ano-inteiro" style="cursor:pointer;">${resumo.ano}</span>
        <button type="button" id="btn-ano-proximo" aria-label="Próximo ano">›</button>
      </div>
    `;

    meses.forEach((m) => {
      let altura = 2;
      if (m.quantidade > 0) {
        const proporcao = maxValor > 0 ? valorMes(m) / maxValor : (maxQtd > 0 ? m.quantidade / maxQtd : 0);
        altura = Math.max(6, Math.round(proporcao * 40));
      }
      const ativo = estado.mes === m.mes && !document.getElementById("f-data-inicio").value && !document.getElementById("f-data-fim").value;
      const tituloTooltip =
        m.quantidade > 0
          ? `${NOMES_MESES[m.mes - 1]} de ${resumo.ano}: ${m.quantidade} nota(s) · ${formatarMoeda(valorMes(m))}`
          : `${NOMES_MESES[m.mes - 1]} de ${resumo.ano}: sem notas`;

      html += `
        <button type="button" class="mes ${ativo ? "on" : ""} ${m.quantidade === 0 ? "vazio-mes" : ""}"
                data-mes="${m.mes}" aria-pressed="${ativo ? "true" : "false"}" title="${escaparHtml(tituloTooltip)}">
          <i style="height:${altura}px"></i>
          <span>${SIGLAS_MESES[m.mes - 1]}</span>
        </button>
      `;
    });

    container.innerHTML = html;

    document.getElementById("btn-ano-anterior").addEventListener("click", () => {
      estado.ano -= 1;
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(false);
    });

    document.getElementById("btn-ano-proximo").addEventListener("click", () => {
      estado.ano += 1;
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(false);
    });

    document.getElementById("btn-ano-inteiro").addEventListener("click", () => {
      estado.mes = null;
      document.getElementById("f-data-inicio").value = "";
      document.getElementById("f-data-fim").value = "";
      estado.pagina = 1;
      estado.selecionados.clear();
      renderizarRegua(estado.resumoAnual);
      carregarListaNotas();
    });

    container.querySelectorAll("button.mes").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = Number(btn.getAttribute("data-mes"));
        document.getElementById("f-data-inicio").value = "";
        document.getElementById("f-data-fim").value = "";
        estado.mes = m;
        estado.pagina = 1;
        estado.selecionados.clear();
        renderizarRegua(estado.resumoAnual);
        carregarListaNotas();
      });
    });
  }

  function renderizarTabelaNotas(itens) {
    estado.itensPagina = itens || [];
    const tbody = document.getElementById("tbody-notas");

    if (estado.itensPagina.length === 0) {
      const mesTexto = estado.mes ? `${NOMES_MESES[estado.mes - 1]} de ${estado.ano}` : `${estado.ano}`;
      tbody.innerHTML = `
        <tr>
          <td colspan="9" class="estado-tabela">
            <strong>Nenhuma nota encontrada em ${escaparHtml(mesTexto)}</strong>
            <span>Escolha outro mês na régua acima, troque o ano ou ajuste os filtros.</span>
            <div class="acoes">
              <button type="button" id="btn-vazio-ver-ano" class="btn-secundario">Ver o ano inteiro (${estado.ano})</button>
              <button type="button" id="btn-vazio-limpar" class="link">Limpar filtros</button>
            </div>
          </td>
        </tr>
      `;
      const btnVerAno = document.getElementById("btn-vazio-ver-ano");
      if (btnVerAno) {
        btnVerAno.addEventListener("click", () => {
          estado.mes = null;
          document.getElementById("f-data-inicio").value = "";
          document.getElementById("f-data-fim").value = "";
          estado.pagina = 1;
          renderizarRegua(estado.resumoAnual);
          carregarListaNotas();
        });
      }
      const btnLimpar = document.getElementById("btn-vazio-limpar");
      if (btnLimpar) {
        btnLimpar.addEventListener("click", limparFiltros);
      }
      atualizarTituloEBotoes();
      return;
    }

    tbody.innerHTML = "";
    estado.itensPagina.forEach((n) => {
      const tr = document.createElement("tr");
      const marcado = estado.selecionados.has(n.id) ? "checked" : "";

      if (ehCTe()) {
        const seloMod =
          n.modelo && n.modelo !== "57"
            ? ` <span class="selo selo-alerta">Mod. ${escaparHtml(n.modelo)}</span>`
            : "";
        const seloSit =
          n.situacao && n.situacao !== "AUTORIZADA"
            ? ` <span class="selo selo-erro">${escaparHtml(n.situacao)}</span>`
            : "";
        const seloPapel = `<span class="selo selo-info">${escaparHtml(n.papel_empresa || "OUTRO")}</span>`;
        const rota = n.uf_inicio || n.uf_fim ? `${n.uf_inicio || "?"} → ${n.uf_fim || "?"}` : "-";

        const podePdf = !window.TelesysAuth || window.TelesysAuth.temPermissao("pdf");
        const btnDacteHtml =
          podePdf && (!n.modelo || n.modelo === "57")
            ? `<button type="button" data-pdf-cte="${n.id}" data-num-cte="${escaparHtml(n.numero || n.id)}">PDF</button>`
            : "";

        tr.innerHTML = `
          <td><input type="checkbox" class="chk-nota" data-id="${n.id}" aria-label="Selecionar CT-e ${escaparHtml(n.numero)}" ${marcado} /></td>
          <td>${formatarDataDiaMes(n.data_emissao)}</td>
          <td class="r">${escaparHtml(n.numero || "-")}</td>
          <td>
            <b>${escaparHtml(n.nome_emitente || "-")}${seloMod}${seloSit}</b>
            <small>${escaparHtml(n.cnpj_emitente_formatado || "")} · ${seloPapel} · ${escaparHtml(n.modal_nome || "")}</small>
          </td>
          <td>${escaparHtml(rota)}</td>
          <td class="r">${formatarNumeroBR(n.valor_prestacao)}</td>
          <td class="r">${formatarNumeroBR(n.valor_icms)}</td>
          <td class="r v">${formatarNumeroBR(n.valor_receber)}</td>
          <td class="a">
            <button type="button" data-ver-nota="${n.id}">Ver</button>
            ${btnDacteHtml}
          </td>
        `;
      } else if (ehNFe()) {
        const seloResumo = !n.tem_xml_completo
          ? ' <span class="selo selo-alerta">Só resumo</span>'
          : "";
        const seloSit =
          n.situacao && n.situacao !== "AUTORIZADA"
            ? ` <span class="selo ${n.situacao === "CANCELADA" ? "selo-erro" : "selo-alerta"}">${escaparHtml(n.situacao)}</span>`
            : "";

        const podePdf = !window.TelesysAuth || window.TelesysAuth.temPermissao("pdf");
        const btnDanfeHtml =
          podePdf && n.tem_xml_completo
            ? `<button type="button" data-pdf-nfe="${n.id}" data-num-nfe="${escaparHtml(n.numero || n.id)}">PDF</button>`
            : "";

        tr.innerHTML = `
          <td><input type="checkbox" class="chk-nota" data-id="${n.id}" aria-label="Selecionar NF-e ${escaparHtml(n.numero)}" ${marcado} /></td>
          <td>${formatarDataDiaMes(n.data_emissao)}</td>
          <td class="r">${escaparHtml(n.numero || "-")}</td>
          <td>
            <b>${escaparHtml(n.nome_emitente || "-")}${seloResumo}${seloSit}</b>
            <small>${escaparHtml(n.cnpj_emitente_formatado || "")}</small>
          </td>
          <td>${escaparHtml(n.uf_emitente || "-")}</td>
          <td class="r">${formatarNumeroBR(n.valor_icms)}</td>
          <td class="r">${formatarNumeroBR(n.valor_ipi)}</td>
          <td class="r v">${formatarNumeroBR(n.valor_total)}</td>
          <td class="a">
            <button type="button" data-ver-nota="${n.id}">Ver</button>
            ${btnDanfeHtml}
          </td>
        `;
      } else {
        const tagSit =
          n.situacao && n.situacao !== "ATIVA"
            ? ` <span class="selo ${n.situacao === "CANCELADA" ? "selo-erro" : "selo-alerta"}">${escaparHtml(n.situacao === "CANCELADA" ? "Cancelada" : n.situacao === "SUBSTITUIDA" ? "Substituída" : n.situacao)}</span>`
            : "";
        const munTexto = n.municipio ? `${n.municipio}${n.uf ? "/" + n.uf : ""}` : "-";
        const podePdf = !window.TelesysAuth || window.TelesysAuth.temPermissao("pdf");
        const btnPdfHtml = podePdf ? `<button type="button" data-pdf-nota="${n.id}">PDF</button>` : "";

        tr.innerHTML = `
          <td><input type="checkbox" class="chk-nota" data-id="${n.id}" aria-label="Selecionar nota ${escaparHtml(n.numero)}" ${marcado} /></td>
          <td>${formatarDataDiaMes(n.competencia || n.data_emissao)}</td>
          <td class="r">${escaparHtml(n.numero || "-")}</td>
          <td>
            <b>${escaparHtml(n.nome_prestador || "-")}${tagSit}</b>
            <small>${escaparHtml(n.cnpj_prestador_formatado || "")}</small>
          </td>
          <td>${escaparHtml(munTexto)}</td>
          <td class="r">${formatarNumeroBR(n.valor_iss)}</td>
          <td class="r">${formatarNumeroBR(n.valor_retencoes)}</td>
          <td class="r v">${formatarNumeroBR(n.valor_liquido)}</td>
          <td class="a">
            <button type="button" data-ver-nota="${n.id}">Ver</button>
            ${btnPdfHtml}
          </td>
        `;
      }
      tbody.appendChild(tr);
    });

    tbody.querySelectorAll(".chk-nota").forEach((chk) => {
      chk.addEventListener("change", () => {
        const id = Number(chk.getAttribute("data-id"));
        if (chk.checked) estado.selecionados.add(id);
        else estado.selecionados.delete(id);
        atualizarTituloEBotoes();
      });
    });

    tbody.querySelectorAll("[data-ver-nota]").forEach((btn) => {
      btn.addEventListener("click", () => abrirModalNota(Number(btn.getAttribute("data-ver-nota"))));
    });

    tbody.querySelectorAll("[data-pdf-cte]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.getAttribute("data-pdf-cte"));
        const num = btn.getAttribute("data-num-cte") || String(id);
        btn.disabled = true;
        try {
          const res = await TelesysAPI.baixarBlob(`/api/cte/pdf/dacte/${id}`, `DACTE_CTe_${num}.pdf`, {
            filtroArquivo: "Arquivos PDF (*.pdf)",
          });
          if (!res.cancelado) {
            mostrarAlertaNotas(`DACTE salvo em: ${res.caminho}`, "sucesso");
          }
        } catch (err) {
          mostrarAlertaNotas(`Erro ao gerar DACTE: ${err.message}`, "erro");
        } finally {
          btn.disabled = false;
        }
      });
    });

    tbody.querySelectorAll("[data-pdf-nfe]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.getAttribute("data-pdf-nfe"));
        const num = btn.getAttribute("data-num-nfe") || String(id);
        btn.disabled = true;
        try {
          const res = await TelesysAPI.baixarBlob(`/api/nfe/pdf/danfe/${id}`, `DANFE_NFe_${num}.pdf`, {
            filtroArquivo: "Arquivos PDF (*.pdf)",
          });
          if (!res.cancelado) {
            mostrarAlertaNotas(`DANFE salvo em: ${res.caminho}`, "sucesso");
          }
        } catch (err) {
          mostrarAlertaNotas(`Erro ao gerar DANFE: ${err.message}`, "erro");
        } finally {
          btn.disabled = false;
        }
      });
    });

    tbody.querySelectorAll("[data-pdf-nota]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.getAttribute("data-pdf-nota"));
        btn.disabled = true;
        try {
          const res = await TelesysAPI.baixarBlob(`/api/pdf/danfse/${id}`, `DANFSe_${id}.pdf`, {
            filtroArquivo: "Arquivos PDF (*.pdf)",
          });
          if (!res.cancelado) {
            mostrarAlertaNotas(`DANFSe salvo em: ${res.caminho}`, "sucesso");
          }
        } catch (err) {
          mostrarAlertaNotas(err.message, "erro");
        } finally {
          btn.disabled = false;
        }
      });
    });

    atualizarTituloEBotoes();
  }

  async function carregarListaNotas() {
    const tbody = document.getElementById("tbody-notas");
    tbody.innerHTML = '<tr><td colspan="9" class="estado-tabela">Carregando notas...</td></tr>';
    ocultarAlertaNotas();

    try {
      const qs = montarQueryParams(true);
      const endpoint = ehCTe()
        ? `/api/cte/notas?${qs}`
        : ehNFe()
          ? `/api/nfe/notas?${qs}`
          : `/api/notas?${qs}`;
      const dados = await TelesysAPI.get(endpoint);

      const tot = dados.totalizadores;
      const visao = document.getElementById("f-visao").value;
      const resumoEl = document.getElementById("notas-resumo");

      if (tot.quantidade === 0) {
        resumoEl.innerHTML = "Nenhuma nota encontrada para o período e filtros atuais.";
      } else if (ehCTe()) {
        resumoEl.innerHTML =
          `<b>${tot.quantidade} CT-e(s)</b>, prestações de ${formatarMoeda(tot.valor_prestacao)}, ` +
          `ICMS de ${formatarMoeda(tot.valor_icms)} e valor a receber de <b>${formatarMoeda(tot.valor_receber)}</b>.`;
      } else if (ehNFe()) {
        resumoEl.innerHTML =
          `<b>${tot.quantidade} NF-e(s)</b> (${tot.qtd_completas} completa(s), ${tot.qtd_resumos} só resumo), ` +
          `ICMS de ${formatarMoeda(tot.valor_icms)}, IPI de ${formatarMoeda(tot.valor_ipi)} e total de <b>${formatarMoeda(tot.valor_total)}</b>.`;
      } else {
        const rotuloVisao =
          visao === "emitidas"
            ? (tot.quantidade === 1 ? "nota emitida" : "notas emitidas")
            : visao === "todas"
              ? (tot.quantidade === 1 ? "nota" : "notas")
              : (tot.quantidade === 1 ? "nota recebida" : "notas recebidas");
        resumoEl.innerHTML =
          `<b>${tot.quantidade} ${rotuloVisao}</b>, ${formatarMoeda(tot.valor_servicos)} em serviços. ` +
          `ISS de ${formatarMoeda(tot.valor_iss)}, retenções de ${formatarMoeda(tot.valor_retencoes)} e líquido de <b>${formatarMoeda(tot.valor_liquido)}</b>.`;
      }

      estado.total_paginas = dados.paginacao.total_paginas;
      estado.total_registros = dados.paginacao.total_registros;
      document.getElementById("info-paginacao").textContent =
        `Página ${dados.paginacao.pagina} de ${dados.paginacao.total_paginas}`;
      document.getElementById("btn-pag-anterior").disabled = dados.paginacao.pagina <= 1;
      document.getElementById("btn-pag-proxima").disabled = dados.paginacao.pagina >= dados.paginacao.total_paginas;

      renderizarTabelaNotas(dados.itens);
    } catch (err) {
      document.getElementById("notas-resumo").textContent = "Não foi possível carregar o resumo das notas.";
      tbody.innerHTML = `
        <tr>
          <td colspan="9" class="estado-tabela">
            <strong>Erro ao carregar as notas</strong>
            <span>${escaparHtml(err.message)}</span>
            <div class="acoes">
              <button type="button" id="btn-retry-notas" class="btn-secundario">Tentar novamente</button>
            </div>
          </td>
        </tr>
      `;
      const retry = document.getElementById("btn-retry-notas");
      if (retry) retry.addEventListener("click", carregarListaNotas);
    }
  }

  async function carregarTudoNotas(escolherMelhorMes = false) {
    try {
      const amb = ehCTe()
        ? (window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao")
        : ehNFe()
          ? (window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao")
          : (window.TelesysApp ? window.TelesysApp.obterAmbienteAtivo() : "producao_restrita");
      const visao = document.getElementById("f-visao").value;
      const tipoData = document.getElementById("f-tipo-data").value;
      const situacao = document.getElementById("f-situacao").value;

      const qs = new URLSearchParams({
        ambiente: amb,
        ano: String(estado.ano),
      });
      if (!ehCTe()) qs.set("visao", visao);
      if (!ehNFe() && !ehCTe()) qs.set("tipo_data", tipoData);
      if (situacao) qs.set("situacao", situacao);

      const urlResumo = ehCTe()
        ? `/api/cte/notas/resumo-anual?${qs.toString()}`
        : ehNFe()
          ? `/api/nfe/notas/resumo-anual?${qs.toString()}`
          : `/api/notas/resumo-anual?${qs.toString()}`;
      const resumo = await TelesysAPI.get(urlResumo);
      estado.resumoAnual = resumo;

      // Na primeira abertura, se o mês atual estiver vazio, pula para o mês mais recente com notas
      if (escolherMelhorMes && estado.mes) {
        const mesAtualDados = (resumo.meses || []).find((m) => m.mes === estado.mes);
        if (!mesAtualDados || mesAtualDados.quantidade === 0) {
          const comNotas = (resumo.meses || []).filter((m) => m.quantidade > 0);
          if (comNotas.length > 0) {
            estado.mes = comNotas[comNotas.length - 1].mes;
          }
        }
      }

      renderizarRegua(resumo);
    } catch (err) {
      mostrarAlertaNotas(`Erro ao carregar a régua mensal: ${err.message}`, "erro");
    }

    await carregarListaNotas();
  }

  function limparFiltros() {
    document.getElementById("f-busca").value = "";
    document.getElementById("f-situacao").value = "";
    document.getElementById("f-data-inicio").value = "";
    document.getElementById("f-data-fim").value = "";
    document.getElementById("f-municipio").value = "";
    document.getElementById("f-valor-min").value = "";
    document.getElementById("f-valor-max").value = "";
    document.getElementById("f-iss-retido").value = "todos";
    ["f-cte-papel", "f-cte-tipo", "f-cte-modal", "f-cte-uf-ini", "f-cte-uf-fim"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.value = "";
    });
    estado.pagina = 1;
    estado.selecionados.clear();
    carregarTudoNotas(false);
  }

  async function abrirModalNota(notaId) {
    const modal = document.getElementById("modal-nota");
    const corpo = document.getElementById("modal-nota-corpo");
    corpo.innerHTML = '<div class="estado-tabela">Carregando dados do XML...</div>';
    modal.classList.add("aberto");

    try {
      const urlDet = ehCTe()
        ? `/api/cte/notas/${notaId}`
        : ehNFe()
          ? `/api/nfe/notas/${notaId}`
          : `/api/notas/${notaId}`;
      const dados = await TelesysAPI.get(urlDet);
      const n = dados.nota;
      const d = dados.detalhes_xml;
      document.getElementById("modal-nota-titulo").textContent = `${
        ehCTe() ? "CT-e" : ehNFe() ? "NF-e" : "NFS-e"
      } nº ${n.numero || "-"}`;
      document.getElementById("modal-nota-subtitulo").textContent = `Chave ${n.chave_acesso}`;

      let html = "";
      if (d && ehCTe()) {
        const podePdf = !window.TelesysAuth || window.TelesysAuth.temPermissao("pdf");
        if (podePdf && d.modelo === "57") {
          html += `
            <div class="acoes" style="margin-bottom: 14px;">
              <button type="button" id="btn-modal-baixar-dacte" class="btn-primario btn-medio">Baixar DACTE (PDF)</button>
            </div>
          `;
        }
        if (d.aviso_modelo) {
          html += `<div class="alerta visivel alerta-alerta">${escaparHtml(d.aviso_modelo)}</div>`;
        }
        html += `
          <div class="modal-grupo">
            <h3>Identificação do CT-e</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Número / Série / Modelo</dt><dd>${escaparHtml(d.identificacao.numero)} · série ${escaparHtml(d.identificacao.serie || "-")} · mod. ${escaparHtml(d.modelo)}</dd></div>
              <div class="linha-def"><dt>Tipo / Modal</dt><dd>${escaparHtml(d.identificacao.tp_cte)} · ${escaparHtml(d.identificacao.modal)}</dd></div>
              <div class="linha-def"><dt>Papel da empresa</dt><dd><b>${escaparHtml(d.identificacao.papel_empresa)}</b></dd></div>
              <div class="linha-def"><dt>Rota</dt><dd>${escaparHtml(d.identificacao.origem || "-")} → ${escaparHtml(d.identificacao.destino || "-")}</dd></div>
              <div class="linha-def"><dt>CFOP / Natureza</dt><dd>${escaparHtml(d.identificacao.cfop || "")} — ${escaparHtml(d.identificacao.nat_op || "-")}</dd></div>
              <div class="linha-def"><dt>Protocolo</dt><dd>${escaparHtml(d.identificacao.protocolo || "-")}</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Atores do transporte</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Transportadora (Emitente)</dt><dd>${escaparHtml(d.emitente.nome || "-")} · ${escaparHtml(d.emitente.documento || "-")}</dd></div>
              <div class="linha-def"><dt>Remetente</dt><dd>${escaparHtml(d.remetente.nome || "-")} · ${escaparHtml(d.remetente.documento || "-")}</dd></div>
              <div class="linha-def"><dt>Destinatário</dt><dd>${escaparHtml(d.destinatario.nome || "-")} · ${escaparHtml(d.destinatario.documento || "-")}</dd></div>
              <div class="linha-def"><dt>Tomador do serviço</dt><dd>${escaparHtml(d.tomador.nome || "-")} · ${escaparHtml(d.tomador.documento || "-")}</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Valores e tributos</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Valor da prestação</dt><dd><b>${formatarMoeda(d.totais.valor_prestacao)}</b></dd></div>
              <div class="linha-def"><dt>Valor a receber</dt><dd><b>${formatarMoeda(d.totais.valor_receber)}</b></dd></div>
              <div class="linha-def"><dt>ICMS</dt><dd>${formatarMoeda(d.totais.valor_icms)}</dd></div>
              <div class="linha-def"><dt>IBS / CBS (Reforma)</dt><dd>IBS ${formatarMoeda(d.totais.valor_ibs)} · CBS ${formatarMoeda(d.totais.valor_cbs)}</dd></div>
              <div class="linha-def"><dt>Produto predominante</dt><dd>${escaparHtml(d.carga.produto_predominante || "-")} (Carga: ${formatarMoeda(d.carga.valor_carga)})</dd></div>
            </dl>
          </div>
        `;
        if (d.chaves_nfe_ocultas) {
          html += `<div class="alerta visivel alerta-info">Chaves de NF-e transportadas indisponíveis por sigilo fiscal (terceiro autorizado — NT 2015.002).</div>`;
        } else if (dados.nfes_vinculadas && dados.nfes_vinculadas.length > 0) {
          const linhasNfe = dados.nfes_vinculadas
            .map(
              (v) =>
                `<tr><td style="font-family:monospace;font-size:11px;">${escaparHtml(v.chave_acesso)}</td><td>${
                  v.encontrada
                    ? `<span class="selo selo-ok">NF-e nº ${escaparHtml(v.numero)} · ${formatarMoeda(v.valor_total)}</span>`
                    : `<span class="selo selo-info">Não importada no Telesys</span>`
                }</td></tr>`
            )
            .join("");
          html += `
            <div class="modal-grupo">
              <h3>NF-e transportadas (${dados.nfes_vinculadas.length})</h3>
              <section class="folha">
                <table>
                  <thead><tr><th>Chave NF-e</th><th>Situação no Telesys</th></tr></thead>
                  <tbody>${linhasNfe}</tbody>
                </table>
              </section>
            </div>
          `;
        }
      } else if (d && ehNFe()) {
        const podePdf = !window.TelesysAuth || window.TelesysAuth.temPermissao("pdf");
        if (podePdf && n.tem_xml_completo) {
          html += `
            <div class="acoes" style="margin-bottom: 14px;">
              <button type="button" id="btn-modal-baixar-danfe" class="btn-primario btn-medio">Baixar DANFE (PDF)</button>
            </div>
          `;
        }
        html += `
          <div class="modal-grupo">
            <h3>Identificação</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Número e série</dt><dd>${escaparHtml(d.identificacao.numero)} · série ${escaparHtml(d.identificacao.serie || "-")}</dd></div>
              <div class="linha-def"><dt>Data de emissão</dt><dd>${escaparHtml(d.identificacao.data_emissao)}</dd></div>
              <div class="linha-def"><dt>Natureza da operação</dt><dd>${escaparHtml(d.identificacao.natureza_operacao || "-")}</dd></div>
              <div class="linha-def"><dt>Situação / XML</dt><dd>${escaparHtml(n.situacao)} · ${n.tem_xml_completo ? "XML completo" : "Só resumo"}</dd></div>
              <div class="linha-def"><dt>Manifestação</dt><dd>${escaparHtml(n.status_manifestacao || "PENDENTE")}</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Emitente e destinatário</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Emitente</dt><dd>${escaparHtml(d.emitente.nome)} (${escaparHtml(d.emitente.documento)})</dd></div>
              <div class="linha-def"><dt>Destinatário</dt><dd>${d.destinatario ? `${escaparHtml(d.destinatario.nome)} (${escaparHtml(d.destinatario.documento)})` : "-"}</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Totais</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Produtos</dt><dd>${formatarMoeda(d.totais.valor_produtos)}</dd></div>
              <div class="linha-def"><dt>ICMS / IPI</dt><dd>${formatarMoeda(d.totais.valor_icms)} / ${formatarMoeda(d.totais.valor_ipi)}</dd></div>
              <div class="linha-def"><dt>IBS / CBS</dt><dd>${formatarMoeda(d.totais.valor_ibs)} / ${formatarMoeda(d.totais.valor_cbs)}</dd></div>
              <div class="linha-def"><dt>Valor total da NF-e</dt><dd><b>${formatarMoeda(d.totais.valor_total)}</b></dd></div>
            </dl>
          </div>
        `;
        if (d.itens && d.itens.length > 0) {
          const linhasItens = d.itens
            .map(
              (it) =>
                `<tr><td>${escaparHtml(it.item)}</td><td><b>${escaparHtml(it.descricao)}</b><small>NCM ${escaparHtml(it.ncm)} · CFOP ${escaparHtml(it.cfop)}</small></td><td class="r">${it.quantidade} ${escaparHtml(it.unidade)}</td><td class="r">${formatarNumeroBR(it.valor_total)}</td></tr>`
            )
            .join("");
          html += `
            <div class="modal-grupo">
              <h3>Itens da NF-e (${d.itens.length})</h3>
              <section class="folha">
                <table>
                  <thead><tr><th>#</th><th>Produto</th><th class="r">Qtd</th><th class="r">Total (R$)</th></tr></thead>
                  <tbody>${linhasItens}</tbody>
                </table>
              </section>
            </div>
          `;
        }
      } else if (d) {
        html += `
          <div class="modal-grupo">
            <h3>Identificação</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Número e série</dt><dd>${escaparHtml(d.identificacao.numero)} · série ${escaparHtml(d.identificacao.serie || "-")}</dd></div>
              <div class="linha-def"><dt>Competência</dt><dd>${formatarDataCompleta(d.identificacao.competencia)}</dd></div>
              <div class="linha-def"><dt>Data de emissão</dt><dd>${escaparHtml(d.identificacao.data_emissao)}</dd></div>
              <div class="linha-def"><dt>Município</dt><dd>${escaparHtml(d.identificacao.municipio_incidencia || d.identificacao.municipio_emissao)}${d.identificacao.uf ? "/" + escaparHtml(d.identificacao.uf) : ""}</dd></div>
              <div class="linha-def"><dt>Situação</dt><dd>${escaparHtml(n.situacao)}</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Prestador e tomador</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Prestador</dt><dd>${escaparHtml(d.prestador.nome)} (${escaparHtml(d.prestador.documento)})</dd></div>
              <div class="linha-def"><dt>Tomador</dt><dd>${escaparHtml(d.tomador.nome || "-")} (${escaparHtml(d.tomador.documento || "-")})</dd></div>
            </dl>
          </div>
          <div class="modal-grupo">
            <h3>Serviço e valores</h3>
            <dl class="lista-definicao">
              <div class="linha-def"><dt>Código tributação</dt><dd>${escaparHtml(d.servico.codigo_tributacao_nacional || "-")}</dd></div>
              <div class="linha-def"><dt>Descrição</dt><dd>${escaparHtml(d.servico.descricao_servico || "-")}</dd></div>
              <div class="linha-def"><dt>Valor dos serviços</dt><dd>${formatarMoeda(d.valores.valor_servicos)}</dd></div>
              <div class="linha-def"><dt>ISS (${d.valores.iss_retido ? "retido" : "não retido"})</dt><dd>${formatarMoeda(d.valores.valor_iss)}</dd></div>
              <div class="linha-def"><dt>Total de retenções</dt><dd>${formatarMoeda(d.valores.valor_retencoes)}</dd></div>
              <div class="linha-def"><dt>Valor líquido</dt><dd>${formatarMoeda(d.valores.valor_liquido)}</dd></div>
              <div class="linha-def"><dt>IBS / CBS</dt><dd>${formatarMoeda(d.valores.valor_ibs)} / ${formatarMoeda(d.valores.valor_cbs)}</dd></div>
            </dl>
          </div>
        `;
      }

      if (dados.eventos && dados.eventos.length > 0) {
        const linhasEv = dados.eventos
          .map(
            (e) =>
              `<tr><td>${escaparHtml(e.tipo_evento)}</td><td>${escaparHtml(e.data_evento || "-")}</td><td>${escaparHtml(e.descricao || "-")}</td></tr>`
          )
          .join("");
        html += `
          <div class="modal-grupo">
            <h3>Eventos vinculados</h3>
            <section class="folha">
              <table>
                <thead><tr><th>Tipo</th><th>Data</th><th>Descrição</th></tr></thead>
                <tbody>${linhasEv}</tbody>
              </table>
            </section>
          </div>
        `;
      }

      if (dados.xml_original) {
        html += `
          <div class="modal-grupo">
            <h3>XML original</h3>
            <pre class="xml-pre">${escaparHtml(dados.xml_original)}</pre>
          </div>
        `;
      }

      corpo.innerHTML = html;
      const btnModalDacte = document.getElementById("btn-modal-baixar-dacte");
      if (btnModalDacte) {
        btnModalDacte.addEventListener("click", async () => {
          btnModalDacte.disabled = true;
          btnModalDacte.textContent = "Gerando DACTE...";
          try {
            const res = await TelesysAPI.baixarBlob(
              `/api/cte/pdf/dacte/${notaId}`,
              `DACTE_CTe_${n.numero || notaId}.pdf`,
              { filtroArquivo: "Arquivos PDF (*.pdf)" }
            );
            if (!res.cancelado) {
              mostrarAlertaNotas(`DACTE salvo em: ${res.caminho}`, "sucesso");
            }
          } catch (err) {
            mostrarAlertaNotas(`Erro ao gerar DACTE: ${err.message}`, "erro");
          } finally {
            btnModalDacte.disabled = false;
            btnModalDacte.textContent = "Baixar DACTE (PDF)";
          }
        });
      }
      const btnModalDanfe = document.getElementById("btn-modal-baixar-danfe");
      if (btnModalDanfe) {
        btnModalDanfe.addEventListener("click", async () => {
          btnModalDanfe.disabled = true;
          btnModalDanfe.textContent = "Gerando DANFE...";
          try {
            const res = await TelesysAPI.baixarBlob(
              `/api/nfe/pdf/danfe/${notaId}`,
              `DANFE_NFe_${n.numero || notaId}.pdf`,
              { filtroArquivo: "Arquivos PDF (*.pdf)" }
            );
            if (!res.cancelado) {
              mostrarAlertaNotas(`DANFE salvo em: ${res.caminho}`, "sucesso");
            }
          } catch (err) {
            mostrarAlertaNotas(`Erro ao gerar DANFE: ${err.message}`, "erro");
          } finally {
            btnModalDanfe.disabled = false;
            btnModalDanfe.textContent = "Baixar DANFE (PDF)";
          }
        });
      }
    } catch (err) {
      corpo.innerHTML = `<div class="alerta visivel alerta-erro">${escaparHtml(err.message)}</div>`;
    }
  }

  // Permite o Painel pular direto para um mês específico em Notas
  window.TelesysNotas = {
    abrirMes: (ano, mes) => {
      estado.ano = ano;
      estado.mes = mes;
      estado.pagina = 1;
      estado.selecionados.clear();
      document.getElementById("f-data-inicio").value = "";
      document.getElementById("f-data-fim").value = "";
      if (window.TelesysApp) window.TelesysApp.navegarPara("notas");
      carregarTudoNotas(false);
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    // Gaveta "Mais filtros"
    const btnMais = document.getElementById("btn-mais-filtros");
    const gaveta = document.getElementById("gaveta-mais-filtros");
    btnMais.addEventListener("click", () => {
      const aberto = gaveta.classList.toggle("aberto");
      btnMais.setAttribute("aria-expanded", aberto ? "true" : "false");
      btnMais.textContent = aberto ? "Menos filtros" : "Mais filtros";
    });

    // Seletor NFS-e / NF-e
    const selTipoDoc = document.getElementById("f-tipo-doc");
    if (selTipoDoc) {
      selTipoDoc.addEventListener("change", () => {
        estado.tipo_doc = selTipoDoc.value;
        estado.ordenar_por = ehNFe() || ehCTe() ? "data_emissao" : "competencia";
        estado.pagina = 1;
        estado.selecionados.clear();
        atualizarCabecalhosTipoDoc();
        carregarTudoNotas(true);
      });
    }

    // Filtros principais
    document.getElementById("f-visao").addEventListener("change", () => {
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(false);
    });

    document.getElementById("f-situacao").addEventListener("change", () => {
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(false);
    });

    document.getElementById("f-busca").addEventListener("input", () => {
      clearTimeout(estado.debounceBusca);
      estado.debounceBusca = setTimeout(() => {
        estado.pagina = 1;
        estado.selecionados.clear();
        carregarListaNotas();
      }, 280);
    });

    document.getElementById("btn-notas-filtrar").addEventListener("click", () => {
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(false);
    });

    document.getElementById("btn-notas-limpar").addEventListener("click", limparFiltros);

    document.getElementById("notas-por-pagina").addEventListener("change", (e) => {
      estado.por_pagina = Number(e.target.value);
      estado.pagina = 1;
      carregarListaNotas();
    });

    document.getElementById("btn-pag-anterior").addEventListener("click", () => {
      if (estado.pagina > 1) {
        estado.pagina -= 1;
        carregarListaNotas();
      }
    });

    document.getElementById("btn-pag-proxima").addEventListener("click", () => {
      if (estado.pagina < estado.total_paginas) {
        estado.pagina += 1;
        carregarListaNotas();
      }
    });

    document.querySelectorAll("th.ordenavel").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.getAttribute("data-ordem");
        if (estado.ordenar_por === col) {
          estado.direcao = estado.direcao === "asc" ? "desc" : "asc";
        } else {
          estado.ordenar_por = col;
          estado.direcao = "desc";
        }
        estado.pagina = 1;
        carregarListaNotas();
      });
    });

    document.getElementById("chk-selecionar-pagina").addEventListener("change", (e) => {
      estado.itensPagina.forEach((item) => {
        if (e.target.checked) estado.selecionados.add(item.id);
        else estado.selecionados.delete(item.id);
      });
      renderizarTabelaNotas(estado.itensPagina);
    });

    document.getElementById("btn-selecionar-todas-filtro").addEventListener("click", async () => {
      try {
        const qs = montarQueryParams(false);
        const urlIds = ehCTe()
          ? `/api/cte/notas/ids?${qs}`
          : ehNFe()
            ? `/api/nfe/notas/ids?${qs}`
            : `/api/notas/ids?${qs}`;
        const resp = await TelesysAPI.get(urlIds);
        estado.selecionados = new Set(resp.ids);
        renderizarTabelaNotas(estado.itensPagina);
        mostrarAlertaNotas(`${resp.total} nota(s) selecionada(s) em todas as páginas do filtro.`, "info");
      } catch (err) {
        mostrarAlertaNotas(err.message, "erro");
      }
    });

    document.getElementById("btn-limpar-selecao").addEventListener("click", () => {
      estado.selecionados.clear();
      renderizarTabelaNotas(estado.itensPagina);
    });

    // Modal Nota fechar
    document.getElementById("btn-fechar-modal-nota").addEventListener("click", () => {
      document.getElementById("modal-nota").classList.remove("aberto");
    });
    document.getElementById("modal-nota").addEventListener("click", (e) => {
      if (e.target.id === "modal-nota") document.getElementById("modal-nota").classList.remove("aberto");
    });

    // ================= MODAL PDF ÚNICO EM LOTE =================
    let idsParaLote = [];
    let jobLoteAtual = null;
    let tipoDocLoteAtual = "NFSE";
    let timerLote = null;

    function mostrarAlertaLote(msg, tipo = "info") {
      const el = document.getElementById("alerta-lote-pdf");
      el.className = `alerta visivel alerta-${tipo}`;
      el.textContent = msg;
    }

    async function salvarPdfDoJob(jobId, nomeArquivo, tipoDoc = tipoDocLoteAtual) {
      const tipoUp = String(tipoDoc || "").toUpperCase();
      const urlBaixar =
        tipoUp === "CTE"
          ? `/api/cte/pdf/lote/${jobId}/baixar`
          : tipoUp === "NFE"
            ? `/api/nfe/pdf/lote/${jobId}/baixar`
            : `/api/pdf/lote/${jobId}/baixar`;
      const nomePadrao =
        tipoUp === "CTE"
          ? "TelesysCTe_lote.pdf"
          : tipoUp === "NFE"
            ? "TelesysNFe_lote.pdf"
            : "TelesysNFSe_lote.pdf";
      const res = await TelesysAPI.baixarBlob(urlBaixar, nomeArquivo || nomePadrao, {
        filtroArquivo: "Arquivos PDF (*.pdf)",
      });
      if (!res.cancelado) {
        mostrarAlertaLote(`PDF em lote salvo em: ${res.caminho}`, "sucesso");
      }
    }

    document.getElementById("btn-baixar-lote-principal").addEventListener("click", async () => {
      try {
        if (estado.selecionados.size > 0) {
          idsParaLote = Array.from(estado.selecionados);
        } else {
          const qs = montarQueryParams(false);
          const urlIds = ehCTe()
            ? `/api/cte/notas/ids?${qs}`
            : ehNFe()
              ? `/api/nfe/notas/ids?${qs}`
              : `/api/notas/ids?${qs}`;
          const resp = await TelesysAPI.get(urlIds);
          idsParaLote = resp.ids || [];
        }
        if (idsParaLote.length === 0) return;

        tipoDocLoteAtual = estado.tipo_doc;
        document.getElementById("lote-pdf-subtitulo").textContent = `${idsParaLote.length} ${
          ehCTe() ? "CT-e(s)" : ehNFe() ? "NF-e(s)" : "nota(s)"
        } pronta(s) para o lote`;
        document.getElementById("lote-periodo").value = obterMesAnoAtual();
        document.getElementById("alerta-lote-pdf").className = "alerta";
        document.getElementById("lote-progresso-box").style.display = "none";
        document.getElementById("lote-falhas-box").style.display = "none";
        document.getElementById("btn-baixar-lote-pronto").style.display = "none";
        document.getElementById("modal-lote-pdf").classList.add("aberto");
      } catch (err) {
        mostrarAlertaNotas(err.message, "erro");
      }
    });

    document.getElementById("btn-fechar-modal-lote").addEventListener("click", () => {
      if (timerLote) {
        clearInterval(timerLote);
        timerLote = null;
      }
      document.getElementById("modal-lote-pdf").classList.remove("aberto");
    });

    document.getElementById("btn-baixar-lote-pronto").addEventListener("click", async () => {
      if (!jobLoteAtual) return;
      try {
        await salvarPdfDoJob(jobLoteAtual.job_id, jobLoteAtual.nome_arquivo);
      } catch (err) {
        mostrarAlertaLote(err.message, "erro");
      }
    });

    document.getElementById("btn-iniciar-lote-pdf").addEventListener("click", async () => {
      if (idsParaLote.length === 0) return;

      const btn = document.getElementById("btn-iniciar-lote-pdf");
      const boxProg = document.getElementById("lote-progresso-box");
      const barra = document.getElementById("lote-progresso-barra");
      const textoProg = document.getElementById("lote-progresso-texto");
      const boxFalhas = document.getElementById("lote-falhas-box");
      const btnBaixar = document.getElementById("btn-baixar-lote-pronto");

      btn.disabled = true;
      btnBaixar.style.display = "none";
      boxFalhas.style.display = "none";
      boxProg.style.display = "block";
      barra.style.width = "5%";
      textoProg.textContent = "Iniciando geração do PDF em lote...";

      try {
        const tipoUp = String(tipoDocLoteAtual || "").toUpperCase();
        const urlIniciar =
          tipoUp === "CTE"
            ? "/api/cte/pdf/lote"
            : tipoUp === "NFE"
              ? "/api/nfe/pdf/lote"
              : "/api/pdf/lote";
        const job = await TelesysAPI.postJson(urlIniciar, {
          nota_ids: idsParaLote,
          ordenar_por: document.getElementById("lote-ordenar").value,
          incluir_capa: document.getElementById("lote-incluir-capa").checked,
          incluir_canceladas: document.getElementById("lote-incluir-canceladas").checked,
          incluir_substituidas: document.getElementById("lote-incluir-substituidas").checked,
          periodo: document.getElementById("lote-periodo").value || "",
        });
        jobLoteAtual = job;

        timerLote = setInterval(async () => {
          try {
            const urlStatus =
              tipoUp === "CTE"
                ? `/api/cte/pdf/lote/${job.job_id}/status`
                : tipoUp === "NFE"
                  ? `/api/nfe/pdf/lote/${job.job_id}/status`
                  : `/api/pdf/lote/${job.job_id}/status`;
            const st = await TelesysAPI.get(urlStatus);
            jobLoteAtual = st;
            barra.style.width = `${st.percentual || 0}%`;
            textoProg.textContent = st.mensagem || "Processando...";

            if (st.status === "CONCLUIDO") {
              clearInterval(timerLote);
              timerLote = null;
              btn.disabled = false;
              btnBaixar.style.display = "inline-block";

              const pendencias = [
                ...(st.falhas || []).map((f) => ({
                  numero: f.numero,
                  nome: f.emitente || f.prestador || "-",
                  motivo: f.erro,
                })),
                ...(st.sem_xml_completo || []).map((r) => ({
                  numero: r.numero,
                  nome: r.emitente || "-",
                  motivo: "Sem XML completo (apenas resumo)",
                })),
              ];

              if (pendencias.length > 0) {
                boxFalhas.style.display = "block";
                document.getElementById("tbody-lote-falhas").innerHTML = pendencias
                  .map(
                    (f) =>
                      `<tr><td>${escaparHtml(f.numero)}</td><td>${escaparHtml(f.nome)}</td><td>${escaparHtml(f.motivo)}</td></tr>`
                  )
                  .join("");
                mostrarAlertaLote(st.mensagem, "alerta");
              } else {
                const extra = st.ignoradas_situacao > 0 ? ` (${st.ignoradas_situacao} cancelada/substituída ignorada)` : "";
                mostrarAlertaLote(`${st.mensagem}${extra}`, "sucesso");
              }

              await salvarPdfDoJob(st.job_id, st.nome_arquivo, tipoDocLoteAtual);
            } else if (st.status === "ERRO") {
              clearInterval(timerLote);
              timerLote = null;
              btn.disabled = false;
              mostrarAlertaLote(st.mensagem || "Erro ao gerar o PDF em lote.", "erro");
            }
          } catch (err) {
            clearInterval(timerLote);
            timerLote = null;
            btn.disabled = false;
            mostrarAlertaLote(err.message, "erro");
          }
        }, 400);
      } catch (err) {
        btn.disabled = false;
        mostrarAlertaLote(err.message, "erro");
      }
    });

    // ================= EXPORTAÇÕES EXCEL E ZIP (FASE 6) =================
    async function obterIdsAlvoExportacao() {
      if (estado.selecionados.size > 0) {
        return Array.from(estado.selecionados);
      }
      const qs = montarQueryParams(false);
      const urlIds = ehCTe()
        ? `/api/cte/notas/ids?${qs}`
        : ehNFe()
          ? `/api/nfe/notas/ids?${qs}`
          : `/api/notas/ids?${qs}`;
      const resp = await TelesysAPI.get(urlIds);
      return resp.ids || [];
    }

    document.getElementById("btn-exportar-excel").addEventListener("click", async () => {
      const btn = document.getElementById("btn-exportar-excel");
      btn.disabled = true;
      try {
        const ids = await obterIdsAlvoExportacao();
        if (ids.length === 0) {
          mostrarAlertaNotas("Nenhuma nota disponível para exportar.", "alerta");
          return;
        }
        const urlExcel = ehCTe()
          ? "/api/cte/exportacao/excel"
          : ehNFe()
            ? "/api/nfe/exportacao/excel"
            : "/api/exportacao/excel";
        const nomeExcel = ehCTe()
          ? "TelesysCTe.xlsx"
          : ehNFe()
            ? "TelesysNFe.xlsx"
            : "TelesysNFSe.xlsx";
        const res = await TelesysAPI.baixarBlob(urlExcel, nomeExcel, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nota_ids: ids, periodo: obterMesAnoAtual() }),
          filtroArquivo: "Planilhas Excel (*.xlsx)",
        });
        if (!res.cancelado) {
          mostrarAlertaNotas(`Planilha Excel salva em: ${res.caminho}`, "sucesso");
        }
      } catch (err) {
        mostrarAlertaNotas(err.message, "erro");
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("btn-exportar-zip").addEventListener("click", async () => {
      const btn = document.getElementById("btn-exportar-zip");
      btn.disabled = true;
      try {
        const ids = await obterIdsAlvoExportacao();
        if (ids.length === 0) {
          mostrarAlertaNotas("Nenhuma nota disponível para exportar.", "alerta");
          return;
        }
        const urlZip = ehCTe()
          ? "/api/cte/exportacao/zip"
          : ehNFe()
            ? "/api/nfe/exportacao/zip"
            : "/api/exportacao/xml-zip";
        const nomeZip = ehCTe()
          ? "TelesysCTe_XMLs.zip"
          : ehNFe()
            ? "TelesysNFe_XMLs.zip"
            : "TelesysNFSe_XMLs.zip";
        const res = await TelesysAPI.baixarBlob(urlZip, nomeZip, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nota_ids: ids, periodo: obterMesAnoAtual() }),
          filtroArquivo: "Arquivos ZIP (*.zip)",
        });
        if (!res.cancelado) {
          mostrarAlertaNotas(`Pacote ZIP de XMLs salvo em: ${res.caminho}`, "sucesso");
        }
      } catch (err) {
        mostrarAlertaNotas(err.message, "erro");
      } finally {
        btn.disabled = false;
      }
    });

    // Botão seguro "Atualizar NF-e / CT-e" (lê apenas a pasta ERP configurada pelo admin)
    const btnAtualizarPasta = document.getElementById("btn-notas-atualizar-pasta");
    if (btnAtualizarPasta) {
      btnAtualizarPasta.addEventListener("click", async () => {
        if (!ehNFe() && !ehCTe()) return;
        const rotuloOriginal = ehCTe() ? "Atualizar CT-e" : "Atualizar NF-e";
        btnAtualizarPasta.disabled = true;
        btnAtualizarPasta.textContent = "Atualizando...";
        ocultarAlertaNotas();
        try {
          const url = ehCTe()
            ? "/api/cte/atualizar-pasta-usuario"
            : "/api/nfe/atualizar-pasta-usuario";
          const res = await TelesysAPI.postJson(url, {
            ano: estado.ano,
            mes: estado.mes,
          });
          await carregarTudoNotas(false);
          const temNovidade = (res.novas_notas || 0) > 0 || (res.novos_eventos || 0) > 0;
          mostrarAlertaNotas(res.mensagem || "Atualização concluída.", temNovidade ? "sucesso" : "info");
          if (temNovidade) {
            window.dispatchEvent(new CustomEvent("telesys:erp-atualizado", { detail: res }));
          }
        } catch (err) {
          mostrarAlertaNotas(err.message || "Não foi possível atualizar a pasta do ERP.", "alerta");
        } finally {
          btnAtualizarPasta.disabled = false;
          btnAtualizarPasta.textContent = rotuloOriginal;
        }
      });
    }

    let syncErpInicioDisparada = false;
    async function executarSyncErpAoAbrir() {
      if (syncErpInicioDisparada) return;
      syncErpInicioDisparada = true;
      try {
        const res = await TelesysAPI.postJson("/api/nfe/atualizar-inicio-erp", {});
        if (res && ((res.total_novas_notas || 0) > 0 || (res.total_novos_eventos || 0) > 0)) {
          await carregarTudoNotas(false);
          mostrarAlertaNotas(res.mensagem, "sucesso");
          window.dispatchEvent(new CustomEvent("telesys:erp-atualizado", { detail: res }));
        }
      } catch (_) {
        // Silencioso ao iniciar (ex.: pasta ainda não configurada, rede offline ou perfil sem permissão)
      }
    }

    window.addEventListener("telesys:pronto", () => {
      if (!estado.inicializado) {
        estado.inicializado = true;
        atualizarCabecalhosTipoDoc();
        carregarTudoNotas(true);
      }
      executarSyncErpAoAbrir();
    });
    window.addEventListener("telesys:ambiente-alterado", () => {
      estado.pagina = 1;
      estado.selecionados.clear();
      carregarTudoNotas(true);
    });
    window.addEventListener("telesys:secao-ativa", (e) => {
      if (e.detail && e.detail.secao === "notas") carregarTudoNotas(false);
    });
  });
})();
