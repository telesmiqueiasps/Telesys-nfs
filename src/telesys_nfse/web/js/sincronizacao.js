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
      if (e.detail && e.detail.secao === "sincronizacao") {
        carregarStatusSync();
        carregarStatusSyncNFe();
        carregarStatusSyncCTe();
      }
    });
    window.addEventListener("telesys:ambiente-alterado", () => {
      carregarStatusSync();
      carregarStatusSyncNFe();
      carregarStatusSyncCTe();
    });

    // ================= SUB-ABA NF-e (PASTA ERP + DISTNSU) =================
    let pollingNFe = null;

    function mostrarAlertaNFe(msg, tipo = "info") {
      const el = document.getElementById("alerta-sync-nfe");
      if (!el) return;
      el.className = `alerta visivel alerta-${tipo}`;
      el.textContent = msg;
    }

    function alternarSubAbaSync(alvo) {
      document.getElementById("painel-sync-nfse").style.display = alvo === "nfse" ? "block" : "none";
      document.getElementById("painel-sync-nfe").style.display = alvo === "nfe" ? "block" : "none";
      document.getElementById("painel-sync-cte").style.display = alvo === "cte" ? "block" : "none";
      document.getElementById("tab-sync-nfse").className = alvo === "nfse" ? "btn-primario btn-medio" : "btn-secundario";
      document.getElementById("tab-sync-nfe").className = alvo === "nfe" ? "btn-primario btn-medio" : "btn-secundario";
      document.getElementById("tab-sync-cte").className = alvo === "cte" ? "btn-primario btn-medio" : "btn-secundario";
      if (alvo === "nfe") carregarStatusSyncNFe();
      else if (alvo === "cte") carregarStatusSyncCTe();
      else carregarStatusSync();
    }

    document.getElementById("tab-sync-nfse").addEventListener("click", () => alternarSubAbaSync("nfse"));
    document.getElementById("tab-sync-nfe").addEventListener("click", () => alternarSubAbaSync("nfe"));
    document.getElementById("tab-sync-cte").addEventListener("click", () => alternarSubAbaSync("cte"));

    async function carregarStatusSyncNFe() {
      try {
        const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao";
        const dados = await TelesysAPI.get(`/api/nfe/sincronizacao/status?ambiente=${encodeURIComponent(amb)}`);

        const inputPasta = document.getElementById("nfe-pasta-import");
        if (inputPasta && !inputPasta.value && dados.pasta_xml_nfe) {
          inputPasta.value = dados.pasta_xml_nfe;
        }

        const c = dados.contadores;
        document.getElementById("nfe-totais-banco").textContent =
          `${c.total_notas} NF-e · ${c.total_completas} completas · ${c.total_resumos} resumos`;

        const st = dados.estado;
        const badge = document.getElementById("badge-sync-nfe-status");
        badge.className = `selo ${classeSeloStatus(st.status)}`;
        badge.textContent = rotuloStatus(st.status);

        document.getElementById("btn-sync-nfe-iniciar").disabled = Boolean(st.em_execucao);
        document.getElementById("btn-sync-nfe-interromper").style.display = st.em_execucao ? "inline-block" : "none";

        const box = document.getElementById("sync-nfe-progresso-box");
        if (st.em_execucao || st.status !== "OCIOSO") {
          box.style.display = "block";
          document.getElementById("sync-nfe-mensagem-live").textContent = st.mensagem || "-";
          document.getElementById("sync-nfe-nsu-atual").textContent = String(st.nsu_atual ?? 0);
          document.getElementById("sync-nfe-max-nsu").textContent = String(st.max_nsu ?? 0);
          document.getElementById("sync-nfe-docs").textContent = String(st.documentos_baixados ?? 0);
          document.getElementById("sync-nfe-cstat").textContent = st.ultimo_cstat || "-";
        }

        if (st.em_execucao && !pollingNFe) {
          pollingNFe = setInterval(carregarStatusSyncNFe, 1200);
        } else if (!st.em_execucao && pollingNFe) {
          clearInterval(pollingNFe);
          pollingNFe = null;
        }

        const sel = document.getElementById("sync-nfe-select-cnpj");
        const valAnt = sel.value;
        sel.innerHTML = '<option value="TODOS">Todas as empresas ativas</option>';
        const tbodyCur = document.getElementById("tbody-cursores-nfe");
        if (!dados.empresas || dados.empresas.length === 0) {
          tbodyCur.innerHTML = '<tr><td colspan="5" class="estado-tabela">Nenhuma empresa cadastrada.</td></tr>';
        } else {
          tbodyCur.innerHTML = "";
          dados.empresas.forEach((emp) => {
            const opt = document.createElement("option");
            opt.value = emp.cnpj;
            opt.textContent = `${emp.cnpj_formatado} — ${emp.razao_social || emp.tipo}`;
            sel.appendChild(opt);

            const proxHtml = emp.bloqueado_consumo_indevido
              ? `<span class="selo selo-alerta">Liberada às ${formatarDataHora(emp.proxima_consulta_em)}</span>`
              : `<span class="selo selo-ok">Liberada agora</span>`;

            const tr = document.createElement("tr");
            tr.innerHTML = `
              <td><b>${emp.cnpj_formatado}</b></td>
              <td>${emp.razao_social || "-"}</td>
              <td class="r"><b>${emp.ultimo_nsu}</b></td>
              <td class="r">${emp.max_nsu}</td>
              <td>${proxHtml}</td>
            `;
            tbodyCur.appendChild(tr);
          });
          if ([...sel.options].some((o) => o.value === valAnt)) sel.value = valAnt;
        }

        const tbodyHist = document.getElementById("tbody-historico-nfe");
        if (!dados.historico || dados.historico.length === 0) {
          tbodyHist.innerHTML = '<tr><td colspan="6" class="estado-tabela">Nenhuma execução NF-e ainda.</td></tr>';
        } else {
          tbodyHist.innerHTML = dados.historico
            .map(
              (h) => `
              <tr>
                <td>${formatarDataHora(h.inicio_em)}</td>
                <td>${h.ambiente === "producao" ? "Produção" : "Homologação"}</td>
                <td>${h.nsu_inicial} → ${h.nsu_final}</td>
                <td>${h.documentos_baixados} / ${h.notas_inseridas} / ${h.eventos_processados}</td>
                <td><span class="selo ${classeSeloStatus(h.status)}">${h.status}</span></td>
                <td>${h.mensagem || "-"}</td>
              </tr>
            `
            )
            .join("");
        }
      } catch (err) {
        mostrarAlertaNFe(err.message, "erro");
      }
    }

    document.getElementById("btn-sync-nfe-atualizar").addEventListener("click", carregarStatusSyncNFe);

    document.getElementById("btn-nfe-importar-pasta").addEventListener("click", async () => {
      const btn = document.getElementById("btn-nfe-importar-pasta");
      const pasta = document.getElementById("nfe-pasta-import").value.trim();
      const anoVal = document.getElementById("nfe-import-ano").value.trim();
      const mesVal = document.getElementById("nfe-import-mes").value.trim();
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao";

      btn.disabled = true;
      btn.textContent = "Importando XMLs da pasta...";
      try {
        const res = await TelesysAPI.postJson("/api/nfe/importar-pasta", {
          pasta_raiz: pasta || null,
          ambiente: amb,
          ano: anoVal ? Number(anoVal) : null,
          mes: mesVal ? Number(mesVal) : null,
        });
        mostrarAlertaNFe(res.mensagem, "sucesso");
        await carregarStatusSyncNFe();
      } catch (err) {
        mostrarAlertaNFe(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Importar XMLs da pasta agora";
      }
    });

    document.getElementById("btn-nfe-limpar-base").addEventListener("click", async () => {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao";
      const nomeAmb = amb === "producao" ? "Produção" : "Homologação";
      const ok = window.confirm(
        `Deseja remover TODAS as NF-e e XMLs de NF-e do ambiente ${nomeAmb}?\n\n` +
          "Isso permite reimportar da pasta correta do ERP.\n" +
          "As notas de serviço (NFS-e) e configurações NÃO serão alteradas."
      );
      if (!ok) return;

      const btn = document.getElementById("btn-nfe-limpar-base");
      btn.disabled = true;
      btn.textContent = "Limpando NF-e...";
      try {
        const res = await TelesysAPI.postJson("/api/nfe/limpar", { ambiente: amb });
        mostrarAlertaNFe(res.mensagem, "sucesso");
        await carregarStatusSyncNFe();
      } catch (err) {
        mostrarAlertaNFe(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Limpar NF-e deste ambiente";
      }
    });

    document.getElementById("btn-sync-nfe-iniciar").addEventListener("click", async () => {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteNFeAtivo() : "homologacao";
      const cnpj = document.getElementById("sync-nfe-select-cnpj").value;
      try {
        const resp = await TelesysAPI.postJson("/api/nfe/sincronizacao/iniciar", {
          ambiente: amb,
          cnpj_consulta: cnpj,
        });
        mostrarAlertaNFe(resp.mensagem, "info");
        await carregarStatusSyncNFe();
      } catch (err) {
        mostrarAlertaNFe(err.message, "erro");
      }
    });

    document.getElementById("btn-sync-nfe-interromper").addEventListener("click", async () => {
      try {
        const resp = await TelesysAPI.postJson("/api/nfe/sincronizacao/interromper", {});
        mostrarAlertaNFe(resp.mensagem, "alerta");
      } catch (err) {
        mostrarAlertaNFe(err.message, "erro");
      }
    });

    // ================= SUB-ABA CT-e (PASTA ERP + DISTNSU) =================
    let pollingCTe = null;

    function mostrarAlertaCTe(msg, tipo = "info") {
      const el = document.getElementById("alerta-sync-cte");
      if (!el) return;
      el.className = `alerta visivel alerta-${tipo}`;
      el.textContent = msg;
    }

    async function carregarStatusSyncCTe() {
      try {
        const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao";
        const dados = await TelesysAPI.get(`/api/cte/sincronizacao/status?ambiente=${encodeURIComponent(amb)}`);

        const inputPasta = document.getElementById("cte-pasta-import");
        if (inputPasta && !inputPasta.value && dados.pasta_xml_cte) {
          inputPasta.value = dados.pasta_xml_cte;
        }

        const c = dados.contadores;
        let totTxt = `${c.total_notas} CT-e · ${c.total_eventos} eventos`;
        if (c.total_outros_modelos > 0) totTxt += ` · ${c.total_outros_modelos} mod. 67/64`;
        document.getElementById("cte-totais-banco").textContent = totTxt;

        const alerta60 = document.getElementById("alerta-cte-60-dias");
        if (alerta60) {
          if (dados.alerta_retencao_60_dias) {
            alerta60.className = "alerta visivel alerta-alerta";
            alerta60.textContent =
              "Atenção: há mais de 60 dias desde a última sincronização de CT-e. O Ambiente Nacional mantém documentos por apenas 3 meses (NT 2015.002).";
          } else {
            alerta60.className = "alerta";
            alerta60.textContent = "";
          }
        }

        const st = dados.estado;
        const badge = document.getElementById("badge-sync-cte-status");
        badge.className = `selo ${classeSeloStatus(st.status)}`;
        badge.textContent = st.em_execucao ? "Consultando..." : st.status;

        document.getElementById("btn-sync-cte-iniciar").disabled = st.em_execucao;
        document.getElementById("btn-sync-cte-interromper").style.display = st.em_execucao ? "inline-block" : "none";

        const boxProg = document.getElementById("sync-cte-progresso-box");
        if (st.em_execucao) {
          boxProg.style.display = "block";
          document.getElementById("sync-cte-mensagem-live").textContent = st.mensagem || "Consultando CT-e...";
          document.getElementById("sync-cte-nsu-atual").textContent = st.nsu_atual;
          document.getElementById("sync-cte-max-nsu").textContent = st.max_nsu;
          document.getElementById("sync-cte-docs").textContent = st.documentos_baixados;
          document.getElementById("sync-cte-cstat").textContent = st.ultimo_cstat || "-";
        } else {
          boxProg.style.display = "none";
        }

        if (st.em_execucao && !pollingCTe) {
          pollingCTe = setInterval(carregarStatusSyncCTe, 1200);
        } else if (!st.em_execucao && pollingCTe) {
          clearInterval(pollingCTe);
          pollingCTe = null;
        }

        const sel = document.getElementById("sync-cte-select-cnpj");
        const valAnt = sel.value;
        sel.innerHTML = '<option value="TODOS">Todas as empresas ativas</option>';
        const tbodyCur = document.getElementById("tbody-cursores-cte");
        if (!dados.empresas || dados.empresas.length === 0) {
          tbodyCur.innerHTML = '<tr><td colspan="5" class="estado-tabela">Nenhuma empresa cadastrada.</td></tr>';
        } else {
          tbodyCur.innerHTML = "";
          dados.empresas.forEach((emp) => {
            const opt = document.createElement("option");
            opt.value = emp.cnpj;
            opt.textContent = `${emp.cnpj_formatado} — ${emp.razao_social || emp.tipo}`;
            sel.appendChild(opt);

            let proxHtml = emp.bloqueado_consumo_indevido
              ? `<span class="selo selo-alerta">Liberada às ${formatarDataHora(emp.proxima_consulta_em)}</span>`
              : `<span class="selo selo-ok">Liberada agora</span>`;
            if (emp.alerta_retencao_60_dias) {
              proxHtml += ` <span class="selo selo-erro">${emp.dias_sem_sincronizar}d sem sync</span>`;
            }

            const tr = document.createElement("tr");
            tr.innerHTML = `
              <td><b>${emp.cnpj_formatado}</b></td>
              <td>${emp.razao_social || "-"}</td>
              <td class="r"><b>${emp.ultimo_nsu}</b></td>
              <td class="r">${emp.max_nsu}</td>
              <td>${proxHtml}</td>
            `;
            tbodyCur.appendChild(tr);
          });
          if ([...sel.options].some((o) => o.value === valAnt)) sel.value = valAnt;
        }

        const tbodyHist = document.getElementById("tbody-historico-cte");
        if (!dados.historico || dados.historico.length === 0) {
          tbodyHist.innerHTML = '<tr><td colspan="6" class="estado-tabela">Nenhuma execução CT-e ainda.</td></tr>';
        } else {
          tbodyHist.innerHTML = dados.historico
            .map(
              (h) => `
              <tr>
                <td>${formatarDataHora(h.inicio_em)}</td>
                <td>${h.ambiente === "producao" ? "Produção" : "Homologação"}</td>
                <td>${h.nsu_inicial} → ${h.nsu_final}</td>
                <td>${h.documentos_baixados} / ${h.notas_inseridas} / ${h.eventos_processados}</td>
                <td><span class="selo ${classeSeloStatus(h.status)}">${h.status}</span></td>
                <td>${h.mensagem || "-"}</td>
              </tr>
            `
            )
            .join("");
        }
      } catch (err) {
        mostrarAlertaCTe(err.message, "erro");
      }
    }

    document.getElementById("btn-sync-cte-atualizar").addEventListener("click", carregarStatusSyncCTe);

    document.getElementById("btn-cte-importar-pasta").addEventListener("click", async () => {
      const btn = document.getElementById("btn-cte-importar-pasta");
      const pasta = document.getElementById("cte-pasta-import").value.trim();
      const anoVal = document.getElementById("cte-import-ano").value.trim();
      const mesVal = document.getElementById("cte-import-mes").value.trim();
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao";

      btn.disabled = true;
      btn.textContent = "Importando XMLs de CT-e...";
      try {
        const res = await TelesysAPI.postJson("/api/cte/importar-pasta", {
          pasta_raiz: pasta || null,
          ambiente: amb,
          ano: anoVal ? Number(anoVal) : null,
          mes: mesVal ? Number(mesVal) : null,
        });
        mostrarAlertaCTe(res.mensagem, res.outros_modelos > 0 ? "alerta" : "sucesso");
        await carregarStatusSyncCTe();
      } catch (err) {
        mostrarAlertaCTe(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Importar XMLs de CT-e agora";
      }
    });

    document.getElementById("btn-cte-limpar-base").addEventListener("click", async () => {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao";
      const nomeAmb = amb === "producao" ? "Produção" : "Homologação";
      const ok = window.confirm(
        `Deseja remover TODOS os CT-e e XMLs de CT-e do ambiente ${nomeAmb}?\n\n` +
          "Os arquivos na pasta do ERP, as NFS-e e as NF-e NÃO serão alterados."
      );
      if (!ok) return;

      const btn = document.getElementById("btn-cte-limpar-base");
      btn.disabled = true;
      btn.textContent = "Limpando CT-e...";
      try {
        const res = await TelesysAPI.postJson("/api/cte/limpar", { ambiente: amb });
        mostrarAlertaCTe(res.mensagem, "sucesso");
        await carregarStatusSyncCTe();
      } catch (err) {
        mostrarAlertaCTe(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Limpar CT-e deste ambiente";
      }
    });

    document.getElementById("btn-sync-cte-iniciar").addEventListener("click", async () => {
      const amb = window.TelesysApp ? window.TelesysApp.obterAmbienteCTeAtivo() : "homologacao";
      const cnpj = document.getElementById("sync-cte-select-cnpj").value;
      try {
        const resp = await TelesysAPI.postJson("/api/cte/sincronizacao/iniciar", {
          ambiente: amb,
          cnpj_consulta: cnpj,
        });
        mostrarAlertaCTe(resp.mensagem, "info");
        await carregarStatusSyncCTe();
      } catch (err) {
        mostrarAlertaCTe(err.message, "erro");
      }
    });

    document.getElementById("btn-sync-cte-interromper").addEventListener("click", async () => {
      try {
        const resp = await TelesysAPI.postJson("/api/cte/sincronizacao/interromper", {});
        mostrarAlertaCTe(resp.mensagem, "alerta");
      } catch (err) {
        mostrarAlertaCTe(err.message, "erro");
      }
    });
  });
})();
