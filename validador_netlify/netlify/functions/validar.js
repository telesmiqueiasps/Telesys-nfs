/**
 * Netlify Function de validação assinada (Ed25519) + trava por Hardware ID (machine_id).
 *
 * Como usar no seu projeto do site https://mtsistemvalidador.netlify.app/:
 * 1. Copie esta pasta `netlify/functions/validar.js` para a raiz do seu repositório do Netlify.
 * 2. No painel do Netlify -> Site configuration -> Environment variables, crie:
 *      TELESYS_ED25519_PRIVATE_KEY = <chave privada em Base64 (32 bytes raw) gerada pelo script>
 * 3. No seu clientes.json, você pode opcionalmente listar `maquinas_autorizadas`:
 *      {
 *        "id": "CLIENTE_EXEMPLO",
 *        "status": "ok",
 *        "maquinas_autorizadas": ["TS-1A2B-3C4D-5E6F-7890"]
 *      }
 *    (Se `maquinas_autorizadas` for omitido ou vazio, aceita qualquer máquina com status "ok".)
 */

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const PREFIXO_TOKEN = "TSL1";
const VALIDADE_HORAS = 24;

// Cabeçalho ASN.1 DER PKCS#8 para chave privada Ed25519 raw de 32 bytes
const ED25519_PKCS8_PREFIX = Buffer.from("302e020100300506032b657004220420", "hex");

function b64url(buf) {
  return Buffer.from(buf).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function assinarToken(payloadObj, privRawB64) {
  const raw = Buffer.from(privRawB64.trim(), "base64");
  const der = Buffer.concat([ED25519_PKCS8_PREFIX, raw]);
  const privKey = crypto.createPrivateKey({ key: der, format: "der", type: "pkcs8" });

  // Chaves ordenadas para compatibilidade exata com json.dumps(..., sort_keys=True)
  const ordenado = Object.keys(payloadObj)
    .sort()
    .reduce((acc, k) => {
      acc[k] = payloadObj[k];
      return acc;
    }, {});

  const payloadB64 = b64url(Buffer.from(JSON.stringify(ordenado), "utf8"));
  const dadosAssinar = Buffer.from(`${PREFIXO_TOKEN}.${payloadB64}`, "ascii");
  const assinatura = crypto.sign(null, dadosAssinar, privKey);
  return `${PREFIXO_TOKEN}.${payloadB64}.${b64url(assinatura)}`;
}

function carregarClientesJson() {
  const candidatos = [
    path.join(process.cwd(), "clientes.json"),
    path.join(__dirname, "..", "..", "clientes.json"),
  ];
  for (const arq of candidatos) {
    if (fs.existsSync(arq)) {
      return JSON.parse(fs.readFileSync(arq, "utf8"));
    }
  }
  throw new Error("Arquivo clientes.json não encontrado no site.");
}

exports.handler = async (event) => {
  const headers = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };

  if (event.httpMethod === "GET") {
    return {
      statusCode: 200,
      headers,
      body: JSON.stringify({
        servico: "Telesys Validador Ed25519",
        status: "online",
        chave_configurada: Boolean(process.env.TELESYS_ED25519_PRIVATE_KEY),
      }),
    };
  }

  if (event.httpMethod !== "POST") {
    return { statusCode: 405, headers, body: JSON.stringify({ mensagem: "Use POST." }) };
  }

  const privB64 = process.env.TELESYS_ED25519_PRIVATE_KEY || "";
  if (!privB64) {
    return {
      statusCode: 500,
      headers,
      body: JSON.stringify({ mensagem: "TELESYS_ED25519_PRIVATE_KEY não configurada no Netlify." }),
    };
  }

  let body;
  try {
    body = JSON.parse(event.body || "{}");
  } catch {
    return { statusCode: 400, headers, body: JSON.stringify({ mensagem: "JSON inválido." }) };
  }

  const idReq = String(body.id || "").trim().toUpperCase();
  const machineId = String(body.machine_id || "").trim().toUpperCase();
  if (!idReq || !machineId) {
    return { statusCode: 400, headers, body: JSON.stringify({ mensagem: "Informe id e machine_id." }) };
  }

  let dados;
  try {
    dados = carregarClientesJson();
  } catch (err) {
    return { statusCode: 500, headers, body: JSON.stringify({ mensagem: err.message }) };
  }

  const clientes = Array.isArray(dados.clientes) ? dados.clientes : [];
  const cliente = clientes.find((c) => String(c.id || "").trim().toUpperCase() === idReq);

  if (!cliente) {
    return { statusCode: 403, headers, body: JSON.stringify({ mensagem: "ID validador não encontrado." }) };
  }

  const statusCli = String(cliente.status || "").trim().toLowerCase();
  if (statusCli !== "ok") {
    return {
      statusCode: 403,
      headers,
      body: JSON.stringify({ mensagem: "Acesso bloqueado pelo desenvolvedor. Entre em contato com o suporte." }),
    };
  }

  const autorizadas = Array.isArray(cliente.maquinas_autorizadas)
    ? cliente.maquinas_autorizadas.map((m) => String(m || "").trim().toUpperCase()).filter(Boolean)
    : [];

  if (autorizadas.length > 0 && !autorizadas.includes("*") && !autorizadas.includes(machineId)) {
    return {
      statusCode: 403,
      headers,
      body: JSON.stringify({
        mensagem: `Computador não autorizado (${machineId}). Solicite ao administrador a liberação desta máquina.`,
      }),
    };
  }

  const agoraSeg = Math.floor(Date.now() / 1000);
  const payload = {
    id: idReq,
    machine_id: machineId,
    status: "ok",
    iat: agoraSeg,
    exp: agoraSeg + VALIDADE_HORAS * 3600,
    versao_atual: String(cliente.versao_atual || ""),
    exe_url: String(cliente.exe_url || ""),
    mensagem_update: String(dados.mensagem_update || ""),
  };

  const token = assinarToken(payload, privB64);
  return {
    statusCode: 200,
    headers,
    body: JSON.stringify({ status: "ok", token }),
  };
};
