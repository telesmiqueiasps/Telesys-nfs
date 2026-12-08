/**
 * Tela de Sincronização por NSU (usa o ambiente ativo definido em Configurações).
 */

(() => {
  let intervaloPolling = null;

  function mostrarAlertaSync(mensagem, tipo = "info") {
    const el = document.getElementById("alerta-sync");
    if (!el) return;
    el.className = `alerta visivel alerta-${tipo}`;
    el.textContent = mensagem;
  }

  function formatarDataHora(iso) {
    if (!iso) return "-";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString("pt-BR");
  }

  function rotuloStatus(status) {
    const mapa = {
      OCIOSO: "Ocioso",
      EM_ANDAMENTO: "Em andamento",
      CONCLUIDA: "Concluída",
      INTERROMPIDA: "Interrompida",
      REJEICAO: "Rejeição",
      ERRO: "Erro",
    };
    return mapa[(status || "").toUpperCase()] || status || "Ocioso";
  }

  function classeSeloStatus(status) {
    const s = (status || "").toUpperCase();
    if (s === "CONCLUIDA") return "selo-ok";
    if (s === "EM_ANDAMENTO") return "selo-info";
    if (s === "INTERROMPIDA") return "selo-alerta";
    if (s === "ERRO" || s === "REJEICAO") return "selo-erro";
    return "selo-info";
  }

  function renderizarEstado(estado) {
    const badge = document.getElementById("badge-sync-status");
    const btnIniciar = document.getElementById("btn-sync-iniciar");
    const btnInterromper = document.getElementById("btn-sync-interromper");
    const box = document.getElementById("sync-progresso-box");
    const barra = document.getElementById("sync-progresso-barra");

    badge.className = `selo ${classeSeloStatus(estado.status)}`;
    badge.textContent = rotuloStatus(estado.status);

    btnIniciar.disabled = Boolean(estado.em_execucao);
    btnInterromper.style.display = estado.em_execucao ? "inline-block" : "none";

    if (estado.em_execucao || estado.status !== "OCIOSO") {
      box.style.display = "block";
      barra.className = estado.em_execucao
        ? "progresso-preenchimento indeterminado"
        : "progresso-preenchimento";
      if (!estado.em_execucao) barra.style.width = "100%";
      document.getElementById("sync-mensagem-live").textContent = estado.mensagem || "-";
      document.getElementById("sync-nsu-atual").textContent = String(estado.nsu_atual ?? 0);
      document.getElementById("sync-lotes").textContent = String(estado.lotes_consultados ?? 0);
      document.getElementById("sync-docs").textContent = String(estado.documentos_baixados ?? 0);
      document.getElementById("sync-notas-eventos").textContent = `${estado.notas_inseridas ?? 0} / ${estado.eventos_processados ?? 0}`;
    }

    if (estado.em_execucao && !intervaloPolling) {
      intervaloPolling = setInterval(carregarStatusSync, 1200);
    } else if (!estado.em_execucao && intervaloPolling) {
      clearInterval(intervaloPolling);
      intervaloPolling = null;
    }
  }

  function renderizarEmpresasSync(empresas) {
    const select = document.getElementById("sync-select-cnpj");
    const valorAnterior = select.value;
    select.innerHTML = '<option value="TODOS">Todas as empresas ativas</option>';

    const tbody = document.getElementById("tbody-cursores");
    if (!empresas || empresas.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="estado-tabela">Nenhuma empresa cadastrada em Configurações.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    empresas.forEach((emp) => {
      const opt = document.createElement("option");
      opt.value = emp.cnpj;
      opt.textContent = `${emp.cnpj_formatado} — ${emp.razao_social || emp.tipo}`;
      select.appendChild(opt);

      const tipoLabel = emp.tipo === "MATRIZ" ? "Matriz" : "Filial";
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><b>${emp.cnpj_formatado}</b></td>
        <td>${emp.razao_social || "-"}</td>
        <td><span class="selo ${emp.tipo === "MATRIZ" ? "selo-info" : "selo-ok"}">${tipoLabel}</span></td>
        <td class="r"><b>${emp.ultimo_nsu}</b></td>
        <td>${formatarDataHora(emp.ultima_sincronizacao)}</td>
      `;
      tbody.appendChild(tr);
    });

    if ([...select.options].some((o) => o.value === valorAnterior)) {
      select.value = valorAnterior;
    }
  }

  function renderizarHistorico(historico) {
    const tbody = document.getElementById("tbody-historico-sync");
    if (!historico || historico.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="estado-tabela">Nenhuma sincronização executada ainda.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    historico.forEach((h) => {
      const tr = document.createElement("tr");
      const ambLabel = h.ambiente === "producao" ? "Produção" : "Produção restrita";
      tr.innerHTML = `
        <td>${formatarDataHora(h.inicio_em)}</td>
        <td>${ambLabel}</td>
        <td>${h.cnpj_formatado}</td>
        <td>${h.nsu_inicial} → ${h.nsu_final}</td>
        <td>${h.documentos_baixados} / ${h.notas_inseridas} / ${h.eventos_processados}</td>
        <td><span class="selo ${classeSeloStatus(h.status)}">${rotuloStatus(h.status)}</span></td>
        <td>${h.mensagem || "-"}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  async function carregarStatusSync() {
    try {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteAtivo() : "producao_restrita";
      const dados = await TelesysAPI.get(`/api/sincronizacao/status?ambiente=${encodeURIComponent(amb)}`);
      const ambTexto = dados.ambiente === "producao" ? "Produção" : "Produção restrita";

      document.getElementById("sync-resumo-topo").innerHTML =
        `Ambiente ativo: <b>${ambTexto}</b> (altere em Configurações). ` +
        `Banco atual com <b>${dados.contadores.total_notas} nota(s)</b> e ${dados.contadores.total_eventos} evento(s).`;

      document.getElementById("sync-totais-banco").textContent =
        `${dados.contadores.total_dfe} DF-e · ${dados.contadores.total_notas} notas · ${dados.contadores.total_eventos} eventos`;

      renderizarEstado(dados.estado);
      renderizarEmpresasSync(dados.empresas);
      renderizarHistorico(dados.historico);
    } catch (err) {
      mostrarAlertaSync(`Erro ao consultar status da sincronização: ${err.message}`, "erro");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("btn-sync-atualizar").addEventListener("click", carregarStatusSync);

    document.getElementById("btn-sync-iniciar").addEventListener("click", async () => {
      const ambiente = window.TelesysApp ? window.TelesysApp.obterAmbienteAtivo() : "producao_restrita";
      const cnpj_consulta = document.getElementById("sync-select-cnpj").value;
      try {
        const resp = await TelesysAPI.postJson("/api/sincronizacao/iniciar", {
          ambiente,
          cnpj_consulta,
        });
        mostrarAlertaSync(resp.mensagem, "info");
        renderizarEstado(resp.estado);
      } catch (err) {
        mostrarAlertaSync(err.message, "erro");
      }
    });

    document.getElementById("btn-sync-interromper").addEventListener("click", async () => {
      try {
        const resp = await TelesysAPI.postJson("/api/sincronizacao/interromper", {});
        mostrarAlertaSync(resp.mensagem, "alerta");
      } catch (err) {
        mostrarAlertaSync(err.message, "erro");
      }
    });

    window.addEventListener("telesys:secao-ativa", (e) => {
      if (e.detail && e.detail.secao === "sincronizacao") carregarStatusSync();
    });
    window.addEventListener("telesys:ambiente-alterado", carregarStatusSync);
  });
})();
