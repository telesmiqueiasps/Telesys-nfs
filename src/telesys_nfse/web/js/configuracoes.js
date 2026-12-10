/**
 * Navegação global, tema claro/escuro e tela de Configurações.
 */

(() => {
  let temaAtual = "claro";
  let ambienteAtual = "producao_restrita";
  let ambienteNFeAtual = "homologacao";
  let ambienteCTeAtual = "homologacao";

  function mostrarAlerta(elementoId, mensagem, tipo = "info") {
    const el = document.getElementById(elementoId);
    if (!el) return;
    el.className = `alerta visivel alerta-${tipo}`;
    el.textContent = mensagem;
  }

  function ocultarAlerta(elementoId) {
    const el = document.getElementById(elementoId);
    if (!el) return;
    el.className = "alerta";
    el.textContent = "";
  }

  function formatarDataBR(iso) {
    if (!iso) return "-";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleDateString("pt-BR", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    });
  }

  function formatarBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function aplicarTema(tema) {
    temaAtual = tema === "escuro" ? "escuro" : "claro";
    if (temaAtual === "escuro") {
      document.documentElement.setAttribute("data-tema", "escuro");
    } else {
      document.documentElement.removeAttribute("data-tema");
    }
    const btn = document.getElementById("btn-alternar-tema");
    if (btn) {
      btn.textContent = temaAtual === "escuro" ? "Tema claro" : "Tema escuro";
    }
  }

  function atualizarBadgeAmbiente(ambiente) {
    ambienteAtual = ambiente || "producao_restrita";
    const badge = document.getElementById("badge-ambiente-topo");
    if (!badge) return;
    if (ambienteAtual === "producao") {
      badge.textContent = "Produção";
      badge.className = "";
    } else {
      badge.textContent = "Produção restrita";
      badge.className = "homologacao";
    }
  }

  function navegarPara(destino) {
    document.querySelectorAll("nav.nav-principal button").forEach((b) => {
      const ativo = b.getAttribute("data-secao") === destino;
      b.classList.toggle("on", ativo);
      if (ativo) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });

    document.querySelectorAll(".secao").forEach((s) => s.classList.remove("ativa"));
    const alvo = document.getElementById(`secao-${destino}`);
    if (alvo) alvo.classList.add("ativa");

    window.dispatchEvent(new CustomEvent("telesys:secao-ativa", { detail: { secao: destino } }));
  }

  window.TelesysApp = {
    navegarPara,
    obterAmbienteAtivo: () => ambienteAtual,
    obterAmbienteNFeAtivo: () => ambienteNFeAtual,
    obterAmbienteCTeAtivo: () => ambienteCTeAtual,
  };

  function renderizarCertificado(cert) {
    const badge = document.getElementById("badge-cert-status");
    const detalhes = document.getElementById("cert-detalhes");
    const btnRemover = document.getElementById("btn-remover-cert");

    ocultarAlerta("alerta-vencimento-cert");

    if (!cert || !cert.configurado) {
      badge.className = "selo selo-info";
      badge.textContent = "Não configurado";
      detalhes.style.display = "none";
      btnRemover.style.display = "none";
      return;
    }

    detalhes.style.display = "block";
    btnRemover.style.display = "inline-block";

    document.getElementById("cert-titular").textContent = cert.titular || "-";
    document.getElementById("cert-cnpj").textContent = cert.cnpj_formatado || "Não identificado";
    document.getElementById("cert-raiz").textContent = cert.raiz_cnpj || "-";
    document.getElementById("cert-validade").textContent = `${formatarDataBR(cert.valido_de)} até ${formatarDataBR(cert.valido_ate)}`;
    document.getElementById("cert-emissor").textContent = cert.emissor || "-";
    document.getElementById("cert-cofre").textContent = cert.possui_senha_cofre
      ? "Senha protegida no Cofre do Windows"
      : "Senha ausente — recarregue o certificado";

    if (cert.vencido) {
      badge.className = "selo selo-erro";
      badge.textContent = "Vencido";
      mostrarAlerta(
        "alerta-vencimento-cert",
        `Atenção: este certificado venceu em ${formatarDataBR(cert.valido_ate)}. Carregue um certificado renovado.`,
        "erro"
      );
    } else if (cert.alerta_vencimento) {
      badge.className = "selo selo-alerta";
      badge.textContent = `Vence em ${cert.dias_para_vencer} dia(s)`;
      mostrarAlerta(
        "alerta-vencimento-cert",
        `Atenção: seu certificado vence em ${cert.dias_para_vencer} dia(s) (${formatarDataBR(cert.valido_ate)}).`,
        "alerta"
      );
    } else {
      badge.className = "selo selo-ok";
      badge.textContent = `Válido (${cert.dias_para_vencer} dias)`;
    }
  }

  function renderizarEmpresas(empresas) {
    const tbody = document.getElementById("tbody-empresas");
    if (!empresas || empresas.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="estado-tabela">Nenhuma empresa cadastrada ainda.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    empresas.forEach((emp) => {
      const tr = document.createElement("tr");
      const tipoLabel = emp.tipo === "MATRIZ" ? "Matriz" : "Filial";
      tr.innerHTML = `
        <td><b>${emp.cnpj_formatado}</b></td>
        <td>${emp.razao_social || "-"}</td>
        <td><span class="selo ${emp.tipo === "MATRIZ" ? "selo-info" : "selo-ok"}">${tipoLabel}</span></td>
        <td class="a"><button type="button" class="perigo-link" data-excluir-empresa="${emp.id}">Remover</button></td>
      `;
      tbody.appendChild(tr);
    });

    tbody.querySelectorAll("[data-excluir-empresa]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-excluir-empresa");
        try {
          const resp = await TelesysAPI.del(`/api/configuracoes/empresas/${id}`);
          renderizarEmpresas(resp.empresas);
          mostrarAlerta("alerta-global", resp.mensagem, "sucesso");
        } catch (err) {
          mostrarAlerta("alerta-global", err.message, "erro");
        }
      });
    });
  }

  function renderizarBackups(backups) {
    const tbody = document.getElementById("tbody-backups");
    if (!backups || backups.length === 0) {
      tbody.innerHTML = '<tr><td colspan="3" class="estado-tabela">Nenhum backup criado ainda.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    backups.forEach((b) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${b.arquivo}</td>
        <td>${b.criado_em.replace("T", " ")}</td>
        <td class="r">${formatarBytes(b.tamanho_bytes)}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  async function carregarConfiguracoes() {
    try {
      const saude = await TelesysAPI.get("/api/saude");
      document.getElementById("versao-sistema").textContent = `v${saude.versao}`;
      atualizarBadgeAmbiente(saude.ambiente);

      const podeVerConfig =
        !window.TelesysAuth ||
        window.TelesysAuth.temPermissao("configuracoes") ||
        window.TelesysAuth.temPermissao("painel");

      if (podeVerConfig) {
        const cfg = await TelesysAPI.get("/api/configuracoes");
        document.getElementById("caminho-banco").textContent = cfg.caminho_banco;
        document.getElementById("select-ambiente").value = cfg.ambiente;
        const selAmbNfe = document.getElementById("select-ambiente-nfe");
        if (selAmbNfe && cfg.ambiente_nfe) {
          selAmbNfe.value = cfg.ambiente_nfe;
          ambienteNFeAtual = cfg.ambiente_nfe;
        }
        const inputPastaNfe = document.getElementById("input-pasta-xml-nfe");
        if (inputPastaNfe) inputPastaNfe.value = cfg.pasta_xml_nfe || "";
        const selAmbCte = document.getElementById("select-ambiente-cte");
        if (selAmbCte && cfg.ambiente_cte) {
          selAmbCte.value = cfg.ambiente_cte;
          ambienteCTeAtual = cfg.ambiente_cte;
        }
        const inputPastaCte = document.getElementById("input-pasta-xml-cte");
        if (inputPastaCte) inputPastaCte.value = cfg.pasta_xml_cte || "";

        const selUf = document.getElementById("select-uf-autor");
        if (selUf && cfg.ufs_ibge) {
          selUf.innerHTML = "";
          Object.entries(cfg.ufs_ibge)
            .sort((a, b) => a[1].localeCompare(b[1]))
            .forEach(([cod, sigla]) => {
              const opt = document.createElement("option");
              opt.value = cod;
              opt.textContent = `${sigla} (${cod})`;
              selUf.appendChild(opt);
            });
          if (cfg.uf_autor) selUf.value = cfg.uf_autor;
        }

        aplicarTema(cfg.tema);
        atualizarBadgeAmbiente(cfg.ambiente);
        renderizarCertificado(cfg.certificado);
        renderizarEmpresas(cfg.empresas);
        renderizarBackups(cfg.backups);
      }

      window.dispatchEvent(new CustomEvent("telesys:pronto", { detail: { ambiente: ambienteAtual } }));
    } catch (err) {
      mostrarAlerta("alerta-global", `Erro ao carregar configurações: ${err.message}`, "erro");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("nav.nav-principal button").forEach((btn) => {
      btn.addEventListener("click", () => navegarPara(btn.getAttribute("data-secao")));
    });

    document.getElementById("btn-alternar-tema").addEventListener("click", async () => {
      const novoTema = temaAtual === "claro" ? "escuro" : "claro";
      aplicarTema(novoTema);
      try {
        await TelesysAPI.postJson("/api/configuracoes/preferencias", { tema: novoTema });
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      }
    });

    document.getElementById("btn-salvar-ambiente").addEventListener("click", async () => {
      const ambiente = document.getElementById("select-ambiente").value;
      const ambiente_nfe = document.getElementById("select-ambiente-nfe")?.value;
      const ambiente_cte = document.getElementById("select-ambiente-cte")?.value;
      const uf_autor = document.getElementById("select-uf-autor")?.value;
      const pasta_xml_nfe = document.getElementById("input-pasta-xml-nfe")?.value ?? "";
      const pasta_xml_cte = document.getElementById("input-pasta-xml-cte")?.value ?? "";
      try {
        await TelesysAPI.postJson("/api/configuracoes/preferencias", {
          ambiente,
          ambiente_nfe,
          ambiente_cte,
          uf_autor,
          pasta_xml_nfe,
          pasta_xml_cte,
        });
        atualizarBadgeAmbiente(ambiente);
        if (ambiente_nfe) ambienteNFeAtual = ambiente_nfe;
        if (ambiente_cte) ambienteCTeAtual = ambiente_cte;
        mostrarAlerta("alerta-global", "Configurações de ambiente, UF e pastas ERP salvas com sucesso.", "sucesso");
        window.dispatchEvent(new CustomEvent("telesys:ambiente-alterado", { detail: { ambiente, ambiente_nfe, ambiente_cte } }));
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      }
    });

    document.getElementById("btn-reprocessar-xmls").addEventListener("click", async () => {
      const btn = document.getElementById("btn-reprocessar-xmls");
      btn.disabled = true;
      btn.textContent = "Reprocessando...";
      try {
        const resp = await TelesysAPI.postJson(
          `/api/notas/reprocessar?ambiente=${encodeURIComponent(ambienteAtual)}`,
          {}
        );
        mostrarAlerta("alerta-global", resp.mensagem, "sucesso");
        window.dispatchEvent(new CustomEvent("telesys:ambiente-alterado", { detail: { ambiente: ambienteAtual } }));
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Reprocessar XMLs";
      }
    });

    document.getElementById("form-certificado").addEventListener("submit", async (e) => {
      e.preventDefault();
      ocultarAlerta("resultado-teste-adn");
      const arquivoInput = document.getElementById("input-pfx");
      const senhaInput = document.getElementById("input-senha-pfx");
      const btnSalvar = document.getElementById("btn-salvar-cert");

      if (!arquivoInput.files || arquivoInput.files.length === 0) {
        mostrarAlerta("alerta-global", "Selecione o arquivo .pfx do certificado.", "erro");
        return;
      }

      const formData = new FormData();
      formData.append("arquivo", arquivoInput.files[0]);
      formData.append("senha", senhaInput.value);

      btnSalvar.disabled = true;
      btnSalvar.textContent = "Validando...";
      try {
        const resp = await TelesysAPI.postForm("/api/configuracoes/certificado", formData);
        senhaInput.value = "";
        arquivoInput.value = "";
        mostrarAlerta("alerta-global", resp.mensagem, "sucesso");
        await carregarConfiguracoes();
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      } finally {
        btnSalvar.disabled = false;
        btnSalvar.textContent = "Validar e salvar certificado";
      }
    });

    document.getElementById("btn-testar-adn").addEventListener("click", async () => {
      const btn = document.getElementById("btn-testar-adn");
      const ambiente = document.getElementById("select-ambiente").value;
      btn.disabled = true;
      btn.textContent = "Testando conexão...";
      mostrarAlerta("resultado-teste-adn", "Estabelecendo conexão mTLS com o ADN...", "info");

      try {
        const resp = await TelesysAPI.postJson("/api/configuracoes/certificado/testar", { ambiente });
        mostrarAlerta("resultado-teste-adn", resp.mensagem, resp.sucesso ? "sucesso" : "erro");
      } catch (err) {
        mostrarAlerta("resultado-teste-adn", err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Testar conexão com o ADN";
      }
    });

    document.getElementById("btn-remover-cert").addEventListener("click", async () => {
      try {
        const resp = await TelesysAPI.del("/api/configuracoes/certificado");
        ocultarAlerta("resultado-teste-adn");
        mostrarAlerta("alerta-global", resp.mensagem, "info");
        await carregarConfiguracoes();
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      }
    });

    document.getElementById("form-empresa").addEventListener("submit", async (e) => {
      e.preventDefault();
      const cnpj = document.getElementById("input-cnpj-empresa").value;
      const razao_social = document.getElementById("input-razao-empresa").value;
      const tipo = document.getElementById("select-tipo-empresa").value;

      try {
        const resp = await TelesysAPI.postJson("/api/configuracoes/empresas", {
          cnpj,
          razao_social,
          tipo,
        });
        document.getElementById("input-cnpj-empresa").value = "";
        document.getElementById("input-razao-empresa").value = "";
        renderizarEmpresas(resp.empresas);
        mostrarAlerta("alerta-global", resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      }
    });

    document.getElementById("btn-criar-backup").addEventListener("click", async () => {
      const btn = document.getElementById("btn-criar-backup");
      btn.disabled = true;
      btn.textContent = "Gerando backup...";
      try {
        const resp = await TelesysAPI.postJson("/api/configuracoes/backup", {});
        renderizarBackups(resp.backups);
        mostrarAlerta("alerta-global", resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlerta("alerta-global", err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Criar backup do banco";
      }
    });

    window.addEventListener("telesys:login-ok", carregarConfiguracoes);
  });
})();
