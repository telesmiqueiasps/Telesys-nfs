/**
 * Cliente HTTP local para comunicação autenticada com o backend FastAPI (127.0.0.1).
 * O token de sessão é obtido exclusivamente via ponte desktop do pywebview.
 */

const TelesysAPI = (() => {
  let tokenSessao = null;
  let tokenUsuario = null;

  function definirTokenUsuario(token) {
    tokenUsuario = token || null;
  }

  function limparTokenUsuario() {
    tokenUsuario = null;
  }

  async function inicializarToken() {
    if (tokenSessao) return tokenSessao;

    if (window.pywebview && window.pywebview.api && window.pywebview.api.obter_token) {
      tokenSessao = await window.pywebview.api.obter_token();
      return tokenSessao;
    }

    // Aguarda evento pywebviewready caso a ponte ainda esteja inicializando
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        if (window.__TELESYS_TOKEN__) {
          tokenSessao = window.__TELESYS_TOKEN__;
          resolve(tokenSessao);
        } else {
          reject(new Error("Não foi possível obter o token de sessão da janela desktop."));
        }
      }, 3000);

      window.addEventListener(
        "pywebviewready",
        async () => {
          clearTimeout(timeout);
          try {
            tokenSessao = await window.pywebview.api.obter_token();
            resolve(tokenSessao);
          } catch (err) {
            reject(err);
          }
        },
        { once: true }
      );
    });
  }

  async function requisitar(caminho, opcoes = {}) {
    const token = await inicializarToken();
    const headers = new Headers(opcoes.headers || {});
    headers.set("X-Telesys-Token", token);
    if (tokenUsuario) headers.set("X-Usuario-Token", tokenUsuario);

    const resposta = await fetch(caminho, {
      ...opcoes,
      headers,
    });

    const tipoConteudo = resposta.headers.get("content-type") || "";
    const corpo = tipoConteudo.includes("application/json")
      ? await resposta.json()
      : await resposta.text();

    if (!resposta.ok) {
      const mensagem =
        (corpo && typeof corpo === "object" && (corpo.detail || corpo.mensagem)) ||
        `Erro HTTP ${resposta.status}`;
      throw new Error(mensagem);
    }
    return corpo;
  }

  function _arrayBufferParaBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const pedacos = [];
    const bloco = 0x8000;
    for (let i = 0; i < bytes.length; i += bloco) {
      pedacos.push(String.fromCharCode(...bytes.subarray(i, i + bloco)));
    }
    return btoa(pedacos.join(""));
  }

  async function baixarBlob(caminho, nomePadrao = "arquivo.pdf", opcoes = {}) {
    const token = await inicializarToken();
    const headers = new Headers(opcoes.headers || {});
    headers.set("X-Telesys-Token", token);
    if (tokenUsuario) headers.set("X-Usuario-Token", tokenUsuario);

    const resposta = await fetch(caminho, {
      method: opcoes.method || "GET",
      headers,
      body: opcoes.body,
    });

    if (!resposta.ok) {
      let msg = `Erro HTTP ${resposta.status}`;
      try {
        const corpo = await resposta.json();
        msg = corpo.detail || corpo.mensagem || msg;
      } catch (_) {}
      throw new Error(msg);
    }

    const disp = resposta.headers.get("content-disposition") || "";
    const match = disp.match(/filename="?([^"]+)"?/i);
    const nomeFinal = match ? match[1] : nomePadrao;

    // No app desktop (pywebview), abre o diálogo nativo "Salvar como..." do Windows
    if (window.pywebview && window.pywebview.api && window.pywebview.api.salvar_arquivo_base64) {
      const buffer = await resposta.arrayBuffer();
      const b64 = _arrayBufferParaBase64(buffer);
      const filtro = opcoes.filtroArquivo || "Arquivos PDF (*.pdf)";
      const res = await window.pywebview.api.salvar_arquivo_base64(nomeFinal, b64, filtro);
      if (res && res.cancelado) {
        return { cancelado: true, caminho: null, nome: nomeFinal };
      }
      if (res && res.salvo) {
        return { cancelado: false, caminho: res.caminho, nome: nomeFinal };
      }
      throw new Error((res && res.mensagem) || "Não foi possível salvar o arquivo.");
    }

    const blob = await resposta.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = nomeFinal;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return { cancelado: false, caminho: nomeFinal, nome: nomeFinal };
  }

  return {
    inicializarToken,
    definirTokenUsuario,
    limparTokenUsuario,
    get: (caminho) => requisitar(caminho, { method: "GET" }),
    postJson: (caminho, dados) =>
      requisitar(caminho, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(dados),
      }),
    patchJson: (caminho, dados) =>
      requisitar(caminho, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(dados),
      }),
    postForm: (caminho, formData) =>
      requisitar(caminho, {
        method: "POST",
        body: formData,
      }),
    del: (caminho) => requisitar(caminho, { method: "DELETE" }),
    baixarBlob,
  };
})();
