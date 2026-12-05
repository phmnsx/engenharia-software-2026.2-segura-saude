import { token, sair } from "./auth.js";

export class ApiError extends Error {
  constructor(status, message, retryAfter = null) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

function formatarDetalhe(detail) {
  if (!detail) return "Erro inesperado.";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
  }
  if (detail.mensagem) {
    const texto = detail.codigo ? `${detail.codigo}: ${detail.mensagem}` : detail.mensagem;
    return detail.detalhe ? `${texto} (${detail.detalhe})` : texto;
  }
  return JSON.stringify(detail);
}

async function request(path, options = {}, { semAuth = false } = {}) {
  const headers = { ...(options.headers || {}) };
  const t = token();
  if (t && !semAuth) headers.Authorization = `Bearer ${t}`;
  let resp;
  try {
    resp = await fetch(path, { ...options, headers });
  } catch (e) {
    throw new ApiError(0, "Sem conexao com o servidor. Tente novamente.");
  }
  if (resp.status === 401 && !semAuth) sair();
  let corpo = null;
  try {
    corpo = await resp.json();
  } catch (e) {
    corpo = null;
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, formatarDetalhe(corpo && corpo.detail), resp.headers.get("Retry-After"));
  }
  return corpo;
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export const login = (email, password) =>
  request(
    "/auth/login",
    { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ email, password }) },
    { semAuth: true },
  );

export const listarLotes = (limit = 50) => request(`/metadados/lotes?limit=${limit}`);
export const obterLote = (id) => request(`/metadados/lotes/${encodeURIComponent(id)}`);
export const criarLote = (payload) =>
  request("/metadados/lotes", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });

export const extrairBancoSintetico = (payload) =>
  request("/extracao/banco-sintetico", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });

export async function obterMatriz(idLote) {
  try {
    return await request(`/matriz/lotes/${encodeURIComponent(idLote)}`);
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 503)) return null;
    throw e;
  }
}

export const listarAuditLogs = (limit = 100) => request(`/logs/audit?limit=${limit}`);
export const listarLogsSistema = (limit = 100) => request(`/logs/system?limit=${limit}`);
export const registrarAuditLog = (payload) =>
  request("/logs/audit", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
