/**
 * Aba Admin (exclusiva do proprietário): ID validador online e gestão de usuários/permissões.
 */

(() => {
  const ROTULOS_PERM = {
    painel: "Painel",
    notas: "Notas",
    nfe: "NF-e/Manif.",
    pdf: "PDF",
    exportacao: "Excel/ZIP",
    sincronizacao: "Sync ADN",
    configuracoes: "Config.",
  };

  let usuariosCache = [];

  function escaparHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mostrarAlertaAdmin(msg, tipo = "info") {
    const el = document.getElementById("alerta-admin");
    if (!el) return;
    el.className = `alerta visivel alerta-${tipo}`;
    el.textContent = msg;
  }

  function renderizarResultadoValidador(res) {
    const badge = document.getElementById("badge-admin-validador");
    const box = document.getElementById("resultado-admin-validador");
    if (!res) return;

    if (res.autorizado) {
      badge.className = "selo selo-ok";
      badge.textContent = "Status: ok";
      box.className = "alerta visivel alerta-sucesso";
    } else if (res.status === "nao_configurado") {
      badge.className = "selo selo-alerta";
      badge.textContent = "Não configurado";
      box.className = "alerta visivel alerta-alerta";
    } else {
      badge.className = "selo selo-erro";
      badge.textContent = res.status === "bloqueado" ? "Bloqueado" : "Não autorizado";
      box.className = "alerta visivel alerta-erro";
    }
    box.textContent = res.mensagem;
  }

  function renderizarTabelaUsuarios(usuarios) {
    usuariosCache = usuarios || [];
    const tbody = document.getElementById("tbody-admin-usuarios");
    if (usuariosCache.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="estado-tabela">Nenhum usuário cadastrado.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    usuariosCache.forEach((u) => {
      const tr = document.createElement("tr");
      const permsTexto = u.is_admin
        ? "Acesso total (Proprietário)"
        : Object.entries(u.permissoes || {})
            .filter(([, ok]) => ok)
            .map(([k]) => ROTULOS_PERM[k] || k)
            .join(", ") || "Nenhuma";

      const seloStatus = u.ativo
        ? '<span class="selo selo-ok">Ativo</span>'
        : '<span class="selo selo-erro">Inativo</span>';

      const btnExcluir = u.is_admin
        ? ""
        : `<button type="button" class="perigo-link" data-del-usr="${u.id}">Remover</button>`;

      tr.innerHTML = `
        <td><b>${escaparHtml(u.nome)}</b><small>@${escaparHtml(u.usuario)}</small></td>
        <td><small>${escaparHtml(permsTexto)}</small></td>
        <td>${seloStatus}</td>
        <td class="a">
          <button type="button" data-edit-usr="${u.id}">Editar</button>
          ${btnExcluir}
        </td>
      `;
      tbody.appendChild(tr);
    });

    tbody.querySelectorAll("[data-edit-usr]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number(btn.getAttribute("data-edit-usr"));
        const u = usuariosCache.find((item) => item.id === id);
        if (u) abrirModalEditarUsuario(u);
      });
    });

    tbody.querySelectorAll("[data-del-usr]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.getAttribute("data-del-usr"));
        try {
          const resp = await TelesysAPI.del(`/api/admin/usuarios/${id}`);
          renderizarTabelaUsuarios(resp.usuarios);
          mostrarAlertaAdmin(resp.mensagem, "sucesso");
        } catch (err) {
          mostrarAlertaAdmin(err.message, "erro");
        }
      });
    });
  }

  function abrirModalEditarUsuario(u) {
    document.getElementById("edit-usr-id").value = String(u.id);
    document.getElementById("modal-editar-usuario-titulo").textContent = `Editar ${u.nome}`;
    document.getElementById("modal-editar-usuario-sub").textContent = `@${u.usuario}`;
    document.getElementById("edit-usr-nome").value = u.nome;
    document.getElementById("edit-usr-senha").value = "";
    document.getElementById("edit-usr-ativo").checked = Boolean(u.ativo);

    document.getElementById("wrap-edit-usr-ativo").style.display = u.is_admin ? "none" : "flex";
    document.getElementById("wrap-edit-usr-perms").style.display = u.is_admin ? "none" : "block";

    document.querySelectorAll('input[name="edit_perm"]').forEach((chk) => {
      chk.checked = Boolean((u.permissoes || {})[chk.value]);
    });

    document.getElementById("modal-editar-usuario").classList.add("aberto");
  }

  async function carregarAdmin() {
    if (!window.TelesysAuth || !window.TelesysAuth.obterUsuarioAtual()?.is_admin) return;
    try {
      const dados = await TelesysAPI.get("/api/admin/dados");
      document.getElementById("adm-id-validador").value = dados.id_validador || "";
      const elHw = document.getElementById("adm-machine-id");
      if (elHw) elHw.textContent = dados.machine_id || "-";
      const c = dados.criptografia || {};
      const elCripto = document.getElementById("adm-status-cripto");
      if (elCripto) {
        elCripto.textContent = `${c.cifrados || 0} de ${c.total_xmls || 0} (${c.percentual_cifrado ?? 100}%)`;
      }
      const chkEd = document.getElementById("adm-exigir-ed25519");
      if (chkEd) chkEd.checked = Boolean(dados.exigir_assinatura_ed25519);
      const inpUrl = document.getElementById("adm-url-ed25519");
      if (inpUrl) inpUrl.value = dados.url_validador_assinado || "";
      const inpPub = document.getElementById("adm-pubkey-ed25519");
      if (inpPub) inpPub.value = dados.ed25519_chave_publica || "";
      renderizarTabelaUsuarios(dados.usuarios);
    } catch (err) {
      mostrarAlertaAdmin(`Erro ao carregar dados do Admin: ${err.message}`, "erro");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("form-admin-validador").addEventListener("submit", async (e) => {
      e.preventDefault();
      const idVal = document.getElementById("adm-id-validador").value.trim();
      try {
        const resp = await TelesysAPI.postJson("/api/admin/validador", { id_validador: idVal });
        renderizarResultadoValidador(resp.validacao);
        mostrarAlertaAdmin(resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      }
    });

    document.getElementById("btn-admin-testar-validador").addEventListener("click", async () => {
      const btn = document.getElementById("btn-admin-testar-validador");
      const idVal = document.getElementById("adm-id-validador").value.trim();
      btn.disabled = true;
      btn.textContent = "Validando...";
      try {
        const res = await TelesysAPI.postJson("/api/admin/validador/testar", { id_validador: idVal });
        renderizarResultadoValidador(res);
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Testar validação online";
      }
    });

    document.getElementById("form-admin-novo-usuario").addEventListener("submit", async (e) => {
      e.preventDefault();
      const nome = document.getElementById("adm-nome").value.trim();
      const usuario = document.getElementById("adm-login").value.trim();
      const senha = document.getElementById("adm-senha").value;
      const permissoes = {};
      document.querySelectorAll('#form-admin-novo-usuario input[name="perm"]').forEach((chk) => {
        permissoes[chk.value] = chk.checked;
      });

      try {
        const resp = await TelesysAPI.postJson("/api/admin/usuarios", {
          nome,
          usuario,
          senha,
          permissoes,
          ativo: true,
        });
        document.getElementById("adm-nome").value = "";
        document.getElementById("adm-login").value = "";
        document.getElementById("adm-senha").value = "";
        renderizarTabelaUsuarios(resp.usuarios);
        mostrarAlertaAdmin(resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      }
    });

    document.getElementById("btn-fechar-modal-usuario").addEventListener("click", () => {
      document.getElementById("modal-editar-usuario").classList.remove("aberto");
    });

    document.getElementById("form-editar-usuario").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = Number(document.getElementById("edit-usr-id").value);
      const nome = document.getElementById("edit-usr-nome").value.trim();
      const senha = document.getElementById("edit-usr-senha").value;
      const ativo = document.getElementById("edit-usr-ativo").checked;
      const permissoes = {};
      document.querySelectorAll('input[name="edit_perm"]').forEach((chk) => {
        permissoes[chk.value] = chk.checked;
      });

      try {
        const resp = await TelesysAPI.patchJson(`/api/admin/usuarios/${id}`, {
          nome,
          senha: senha || null,
          ativo,
          permissoes,
        });
        renderizarTabelaUsuarios(resp.usuarios);
        document.getElementById("modal-editar-usuario").classList.remove("aberto");
        mostrarAlertaAdmin(resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      }
    });

    document.getElementById("btn-copiar-machine-id")?.addEventListener("click", async () => {
      const txt = document.getElementById("adm-machine-id")?.textContent || "";
      if (!txt || txt === "-") return;
      try {
        await navigator.clipboard.writeText(txt);
        mostrarAlertaAdmin(`Hardware ID copiado: ${txt}`, "sucesso");
      } catch {
        mostrarAlertaAdmin(`Hardware ID: ${txt}`, "info");
      }
    });

    document.getElementById("btn-admin-criptografar-xmls")?.addEventListener("click", async () => {
      const btn = document.getElementById("btn-admin-criptografar-xmls");
      btn.disabled = true;
      btn.textContent = "Criptografando XMLs...";
      try {
        const res = await TelesysAPI.postJson("/api/admin/seguranca/criptografar-xmls", {});
        mostrarAlertaAdmin(res.mensagem, "sucesso");
        await carregarAdmin();
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Criptografar XMLs pendentes agora";
      }
    });

    document.getElementById("form-admin-seguranca")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const resp = await TelesysAPI.postJson("/api/admin/seguranca/configurar", {
          exigir_assinatura_ed25519: document.getElementById("adm-exigir-ed25519").checked,
          url_validador_assinado: document.getElementById("adm-url-ed25519").value.trim(),
          ed25519_chave_publica: document.getElementById("adm-pubkey-ed25519").value.trim(),
        });
        mostrarAlertaAdmin(resp.mensagem, "sucesso");
      } catch (err) {
        mostrarAlertaAdmin(err.message, "erro");
      }
    });

    window.addEventListener("telesys:secao-ativa", (e) => {
      if (e.detail && e.detail.secao === "admin") carregarAdmin();
    });
  });
})();
