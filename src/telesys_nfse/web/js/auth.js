/**
 * Tela de Login (cards clicáveis por usuário + validação online via ID validador),
 * controle de sessão e aplicação de permissões na interface.
 */

(() => {
  let usuarioSelecionado = null;
  let usuarioAtual = null;

  function iniciais(nome) {
    const partes = String(nome || "U").trim().split(/\s+/).filter(Boolean);
    if (partes.length === 1) return partes[0].slice(0, 2).toUpperCase();
    return (partes[0][0] + partes[partes.length - 1][0]).toUpperCase();
  }

  function escaparHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mostrarAlertaLogin(msg, tipo = "erro") {
    const el = document.getElementById("alerta-login");
    if (!el) return;
    el.className = `alerta visivel alerta-${tipo}`;
    el.textContent = msg;
  }

  function ocultarAlertaLogin() {
    const el = document.getElementById("alerta-login");
    if (!el) return;
    el.className = "alerta";
    el.textContent = "";
  }

  function aplicarPermissoesNaInterface(user) {
    const isAdmin = Boolean(user && user.is_admin);
    const perms = (user && user.permissoes) || {};

    const mapaAbas = {
      painel: isAdmin || Boolean(perms.painel),
      notas: isAdmin || Boolean(perms.notas),
      sincronizacao: isAdmin || Boolean(perms.sincronizacao),
      configuracoes: isAdmin || Boolean(perms.configuracoes),
      admin: isAdmin,
    };

    document.querySelectorAll("nav.nav-principal button").forEach((btn) => {
      const sec = btn.getAttribute("data-secao");
      btn.style.display = mapaAbas[sec] ? "flex" : "none";
    });

    // Botões de PDF e exportação em Notas conforme permissão
    const podePdf = isAdmin || Boolean(perms.pdf);
    const podeExportar = isAdmin || Boolean(perms.exportacao);
    const btnLote = document.getElementById("btn-baixar-lote-principal");
    if (btnLote) btnLote.style.display = podePdf ? "inline-block" : "none";
    const btnXlsx = document.getElementById("btn-exportar-excel");
    if (btnXlsx) btnXlsx.style.display = podeExportar ? "inline-block" : "none";
    const btnZip = document.getElementById("btn-exportar-zip");
    if (btnZip) btnZip.style.display = podeExportar ? "inline-block" : "none";

    document.getElementById("usuario-logado-topo").textContent = user ? user.nome : "";

    // Abre a primeira aba permitida (preferindo Notas)
    const ordem = ["notas", "painel", "sincronizacao", "configuracoes", "admin"];
    const primeira = ordem.find((sec) => mapaAbas[sec]) || "admin";
    if (window.TelesysApp) window.TelesysApp.navegarPara(primeira);
  }

  function renderizarCardsLogin(usuarios) {
    const grade = document.getElementById("grade-login-usuarios");
    if (!usuarios || usuarios.length === 0) {
      grade.innerHTML = '<div class="estado-tabela">Nenhum usuário ativo encontrado.</div>';
      return;
    }

    grade.innerHTML = "";
    usuarios.forEach((u) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "card-usuario";
      btn.setAttribute("data-login-user", u.usuario);
      const seloAdmin = u.is_admin ? ' <span class="selo selo-info">Admin</span>' : "";
      btn.innerHTML = `
        <div class="avatar-usuario">${escaparHtml(iniciais(u.nome))}</div>
        <div>
          <div class="card-usuario-nome">${escaparHtml(u.nome)}${seloAdmin}</div>
          <div class="card-usuario-login">@${escaparHtml(u.usuario)}</div>
        </div>
      `;
      btn.addEventListener("click", () => selecionarUsuarioCard(u, btn));
      grade.appendChild(btn);
    });
  }

  function selecionarUsuarioCard(user, cardEl) {
    usuarioSelecionado = user;
    ocultarAlertaLogin();
    document.querySelectorAll(".card-usuario").forEach((c) => c.classList.remove("selecionado"));
    if (cardEl) cardEl.classList.add("selecionado");

    const form = document.getElementById("form-login");
    form.style.display = "block";
    document.getElementById("label-senha-login").textContent = `Senha de ${user.nome}`;
    const inputSenha = document.getElementById("input-senha-login");
    inputSenha.value = "";
    inputSenha.focus();
  }

  async function carregarTelaLogin() {
    usuarioSelecionado = null;
    document.getElementById("form-login").style.display = "none";
    document.getElementById("tela-login").style.display = "flex";
    document.getElementById("app-principal").style.display = "none";
    ocultarAlertaLogin();

    try {
      const dados = await TelesysAPI.get("/api/auth/usuarios");
      if (dados.tema === "escuro") {
        document.documentElement.setAttribute("data-tema", "escuro");
      } else {
        document.documentElement.removeAttribute("data-tema");
      }
      renderizarCardsLogin(dados.usuarios);
    } catch (err) {
      mostrarAlertaLogin(`Erro ao carregar usuários: ${err.message}`, "erro");
    }
  }

  window.TelesysAuth = {
    obterUsuarioAtual: () => usuarioAtual,
    temPermissao: (chave) => {
      if (!usuarioAtual) return false;
      if (usuarioAtual.is_admin) return true;
      return Boolean((usuarioAtual.permissoes || {})[chave]);
    },
    recarregarLogin: carregarTelaLogin,
  };

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("btn-tema-login").addEventListener("click", () => {
      const escuro = document.documentElement.getAttribute("data-tema") === "escuro";
      if (escuro) document.documentElement.removeAttribute("data-tema");
      else document.documentElement.setAttribute("data-tema", "escuro");
    });

    document.getElementById("btn-cancelar-login").addEventListener("click", () => {
      usuarioSelecionado = null;
      document.querySelectorAll(".card-usuario").forEach((c) => c.classList.remove("selecionado"));
      document.getElementById("form-login").style.display = "none";
      ocultarAlertaLogin();
    });

    document.getElementById("form-login").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!usuarioSelecionado) return;
      ocultarAlertaLogin();

      const senha = document.getElementById("input-senha-login").value;
      const btn = document.getElementById("btn-entrar-login");
      btn.disabled = true;
      btn.textContent = usuarioSelecionado.is_admin ? "Entrando..." : "Validando acesso...";

      try {
        const resp = await TelesysAPI.postJson("/api/auth/login", {
          usuario: usuarioSelecionado.usuario,
          senha,
        });
        TelesysAPI.definirTokenUsuario(resp.token_usuario);
        usuarioAtual = resp.usuario;

        document.getElementById("tela-login").style.display = "none";
        document.getElementById("app-principal").style.display = "block";
        aplicarPermissoesNaInterface(usuarioAtual);

        window.dispatchEvent(new CustomEvent("telesys:login-ok", { detail: { usuario: usuarioAtual } }));
      } catch (err) {
        mostrarAlertaLogin(err.message, "erro");
      } finally {
        btn.disabled = false;
        btn.textContent = "Entrar";
      }
    });

    document.getElementById("btn-sair-sistema").addEventListener("click", async () => {
      try {
        await TelesysAPI.postJson("/api/auth/logout", {});
      } catch (_) {}
      TelesysAPI.limparTokenUsuario();
      usuarioAtual = null;
      await carregarTelaLogin();
    });

    carregarTelaLogin();
  });
})();
