/**
 * Tela de Painel: visão anual, régua interativa, maiores prestadores e saúde do certificado/sync.
 */

(() => {
  const NOMES_MESES = [
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
  ];
  const SIGLAS_MESES = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];

  let anoPainel = new Date().getFullYear();

  function formatarNumeroBR(v) {
    return Number(v || 0).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function formatarMoeda(v) {
    return `R$ ${formatarNumeroBR(v)}`;
  }

  function formatarDataBR(iso) {
    if (!iso) return "-";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleDateString("pt-BR");
  }

  function formatarDataHoraBR(iso) {
    if (!iso) return "Nunca sincronizado";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString("pt-BR");
  }

  function renderizarReguaPainel(resumo) {
    const container = document.getElementById("painel-regua");
    if (!container) return;

    const meses = resumo.meses || [];
    const maxValor = Math.max(...meses.map((m) => m.valor_servicos), 0);
    const maxQtd = Math.max(...meses.map((m) => m.quantidade), 0);
    const mesAtual = new Date().getMonth() + 1;

    let html = `
      <div class="ano-controle">
        <button type="button" id="painel-ano-ant" aria-label="Ano anterior">‹</button>
        <span>${resumo.ano}</span>
        <button type="button" id="painel-ano-prox" aria-label="Próximo ano">›</button>
      </div>
    `;

    meses.forEach((m) => {
      let altura = 2;
      if (m.quantidade > 0) {
        const prop = maxValor > 0 ? m.valor_servicos / maxValor : (maxQtd > 0 ? m.quantidade / maxQtd : 0);
        altura = Math.max(6, Math.round(prop * 40));
      }
      const ativo = resumo.ano === new Date().getFullYear() && m.mes === mesAtual;
      const tip =
        m.quantidade > 0
          ? `${NOMES_MESES[m.mes - 1]}: ${m.quantidade} nota(s) · ${formatarMoeda(m.valor_servicos)}`
          : `${NOMES_MESES[m.mes - 1]}: sem notas`;

      html += `
        <button type="button" class="mes ${ativo ? "on" : ""} ${m.quantidade === 0 ? "vazio-mes" : ""}"
                data-painel-mes="${m.mes}" title="${tip}">
          <i style="height:${altura}px"></i>
          <span>${SIGLAS_MESES[m.mes - 1]}</span>
        </button>
      `;
    });

    container.innerHTML = html;

    document.getElementById("painel-ano-ant").addEventListener("click", () => {
      anoPainel -= 1;
      carregarPainel();
    });
    document.getElementById("painel-ano-prox").addEventListener("click", () => {
      anoPainel += 1;
      carregarPainel();
    });
    container.querySelectorAll("[data-painel-mes]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = Number(btn.getAttribute("data-painel-mes"));
        if (window.TelesysNotas) window.TelesysNotas.abrirMes(anoPainel, m);
      });
    });
  }

  async function carregarPainel() {
    try {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteAtivo() : "producao_restrita";
      const ambNFe = window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao";
      const ambCTe = window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao";
      const [resumo, cfg, sync, resumoNFe, resumoCTe] = await Promise.all([
        TelesysAPI.get(`/api/notas/resumo-anual?ambiente=${encodeURIComponent(amb)}&ano=${anoPainel}`),
        TelesysAPI.get("/api/configuracoes"),
        TelesysAPI.get(`/api/sincronizacao/status?ambiente=${encodeURIComponent(amb)}`),
        TelesysAPI.get(`/api/nfe/painel/resumo?ambiente=${encodeURIComponent(ambNFe)}&ano=${anoPainel}`).catch(() => null),
        TelesysAPI.get(`/api/cte/painel/resumo?ambiente=${encodeURIComponent(ambCTe)}&ano=${anoPainel}`).catch(() => null),
      ]);

      const elNFeResumo = document.getElementById("painel-nfe-resumo");
      const elNFeBase = document.getElementById("painel-nfe-base");
      if (resumoNFe && elNFeResumo && elNFeBase) {
        const totNFe = resumoNFe.total_anual || {};
        const cNFe = resumoNFe.contadores || {};
        elNFeResumo.textContent = `${totNFe.quantidade || 0} NF-e · ${formatarMoeda(totNFe.valor_total || 0)}`;
        elNFeBase.textContent = `${cNFe.total_completas || 0} completas · ${cNFe.total_resumos || 0} só resumo (${
          ambNFe === "producao" ? "Produção" : "Homologação"
        })`;
      }

      const elCTeResumo = document.getElementById("painel-cte-resumo");
      const elCTeBase = document.getElementById("painel-cte-base");
      const elAlertaRet = document.getElementById("alerta-painel-retencao");
      if (resumoCTe && elCTeResumo && elCTeBase) {
        const totCTe = resumoCTe.total_anual || {};
        const cCTe = resumoCTe.contadores || {};
        elCTeResumo.textContent = `${totCTe.quantidade || 0} CT-e · ${formatarMoeda(totCTe.valor_prestacao || 0)}`;
        elCTeBase.textContent = `${cCTe.total_notas || 0} CT-e · ${cCTe.total_eventos || 0} eventos (${
          ambCTe === "producao" ? "Produção" : "Homologação"
        })`;
        if (elAlertaRet) {
          if (resumoCTe.alerta_retencao_60_dias) {
            elAlertaRet.className = "alerta visivel alerta-alerta";
            elAlertaRet.textContent =
              "Atenção: há mais de 60 dias desde a última sincronização de CT-e. O Ambiente Nacional mantém documentos por apenas 3 meses.";
          } else {
            elAlertaRet.className = "alerta";
            elAlertaRet.textContent = "";
          }
        }
      }

      const meses = resumo.meses || [];
      const totalNotas = meses.reduce((acc, m) => acc + m.quantidade, 0);
      const totalServ = meses.reduce((acc, m) => acc + m.valor_servicos, 0);
      const totalLiq = meses.reduce((acc, m) => acc + m.valor_liquido, 0);

      document.getElementById("painel-titulo").textContent = `Painel · ${anoPainel}`;
      document.getElementById("painel-resumo").innerHTML =
        totalNotas > 0
          ? `<b>${totalNotas} nota(s) recebida(s)</b> em ${anoPainel}, somando ${formatarMoeda(totalServ)} em serviços e líquido de <b>${formatarMoeda(totalLiq)}</b>.`
          : `Nenhuma nota recebida encontrada em ${anoPainel} neste ambiente.`;

      renderizarReguaPainel(resumo);

      // Maiores prestadores
      const tbody = document.getElementById("tbody-painel-prestadores");
      const prests = resumo.maiores_prestadores || [];
      if (prests.length === 0) {
        tbody.innerHTML = '<tr><td colspan="4" class="estado-tabela">Sem prestadores registrados neste ano.</td></tr>';
      } else {
        tbody.innerHTML = prests
          .map(
            (p) => `
              <tr>
                <td><b>${p.nome}</b><small>${p.cnpj_formatado || ""}</small></td>
                <td class="r">${p.quantidade}</td>
                <td class="r">${formatarNumeroBR(p.valor_servicos)}</td>
                <td class="r v">${formatarNumeroBR(p.valor_liquido)}</td>
              </tr>
            `
          )
          .join("");
      }

      // Situação do sistema
      document.getElementById("painel-ambiente").textContent =
        amb === "producao" ? "Produção (oficial)" : "Produção restrita (testes)";

      const cert = cfg.certificado;
      if (!cert || !cert.configurado) {
        document.getElementById("painel-cert-status").textContent = "Não configurado";
        document.getElementById("painel-cert-validade").textContent = "-";
      } else if (cert.vencido) {
        document.getElementById("painel-cert-status").innerHTML = `<span class="selo selo-erro">Vencido</span> ${cert.titular}`;
        document.getElementById("painel-cert-validade").textContent = formatarDataBR(cert.valido_ate);
      } else if (cert.alerta_vencimento) {
        document.getElementById("painel-cert-status").innerHTML = `<span class="selo selo-alerta">Vence em ${cert.dias_para_vencer} dia(s)</span>`;
        document.getElementById("painel-cert-validade").textContent = formatarDataBR(cert.valido_ate);
      } else {
        document.getElementById("painel-cert-status").innerHTML = `<span class="selo selo-ok">Válido</span> ${cert.titular}`;
        document.getElementById("painel-cert-validade").textContent = `${formatarDataBR(cert.valido_ate)} (${cert.dias_para_vencer} dias)`;
      }

      const hist = sync.historico || [];
      document.getElementById("painel-ultima-sync").textContent =
        hist.length > 0 ? formatarDataHoraBR(hist[0].inicio_em) : "Nunca sincronizado";

      document.getElementById("painel-total-docs").textContent =
        `${sync.contadores.total_notas} nota(s) · ${sync.contadores.total_eventos} evento(s)`;
    } catch (err) {
      document.getElementById("painel-resumo").textContent = `Erro ao carregar o painel: ${err.message}`;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("btn-painel-ir-sync").addEventListener("click", () => {
      if (window.TelesysApp) window.TelesysApp.navegarPara("sincronizacao");
    });
    document.getElementById("btn-painel-ver-notas").addEventListener("click", () => {
      if (window.TelesysApp) window.TelesysApp.navegarPara("notas");
    });

    window.addEventListener("telesys:secao-ativa", (e) => {
      if (e.detail && e.detail.secao === "painel") carregarPainel();
    });
    window.addEventListener("telesys:ambiente-alterado", carregarPainel);
    window.addEventListener("telesys:erp-atualizado", carregarPainel);
  });
})();
