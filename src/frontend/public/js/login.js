import { entrar, sessao } from "./auth.js";
import { login, ApiError } from "./api.js";
import { mostrarAlerta } from "./ui.js";

if (sessao()) window.location.href = "dashboard.html";

document.getElementById("form-login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const alerta = document.getElementById("alerta");
  const botao = ev.target.querySelector("button[type=submit]");
  const email = document.getElementById("email").value.trim();
  const senha = document.getElementById("senha").value;
  if (!email || !senha) {
    mostrarAlerta(alerta, "erro", "Informe e-mail e senha.");
    return;
  }
  botao.disabled = true;
  try {
    const r = await login(email, senha);
    entrar({ email, role: r.role, token: r.access_token });
    window.location.href = "dashboard.html";
  } catch (e) {
    if (e instanceof ApiError && e.status === 429) {
      const min = Math.max(1, Math.ceil(Number(e.retryAfter || 900) / 60));
      mostrarAlerta(alerta, "erro", `Conta bloqueada por tentativas excessivas. Tente novamente em ${min} min.`);
    } else if (e instanceof ApiError && e.status === 401) {
      mostrarAlerta(alerta, "erro", "E-mail ou senha inválidos.");
    } else {
      mostrarAlerta(alerta, "erro", e.message || "Erro inesperado.");
    }
  } finally {
    botao.disabled = false;
  }
});
