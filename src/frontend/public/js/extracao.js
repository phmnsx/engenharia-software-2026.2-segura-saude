import { PERFIS, exigirPerfil } from "./auth.js";
import { extrairBancoSintetico } from "./api.js";
import { el, limpar, mostrarAlerta, montarSidebar } from "./ui.js";

const s = exigirPerfil([PERFIS.ANALISTA]);
if (s) iniciar(s);

function iniciar(sessao) {
  montarSidebar("extracao", sessao);
  const alerta = document.getElementById("alerta");
  const botao = document.getElementById("extrair");
  const resultado = document.getElementById("resultado");

  document.getElementById("form-extracao").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const baseLegal = document.getElementById("base_legal").value.trim();
    if (!baseLegal) return mostrarAlerta(alerta, "erro", "A base legal é obrigatória (RN01).");
    const payload = {
      base_legal: baseLegal,
      analista_responsavel: sessao.nome,
      schema_name: document.getElementById("schema_name").value.trim() || "public",
    };
    const nome = document.getElementById("nome_lote").value.trim();
    if (nome) payload.nome_lote = nome;

    botao.disabled = true;
    resultado.hidden = true;
    mostrarAlerta(alerta, "info", "Extraindo metadados do banco sintético...");
    try {
      const lote = await extrairBancoSintetico(payload);
      mostrarAlerta(alerta, "ok", `Extração concluída: ${lote.metadados.length} metadado(s) no lote.`);
      mostrarResultado(lote);
    } catch (e) {
      mostrarAlerta(alerta, "erro", e.message);
    }
    botao.disabled = false;
  });

  function mostrarResultado(lote) {
    limpar(resultado);
    resultado.append(
      el("h2", {}, lote.nome_lote),
      el("p", {}, `Base legal: ${lote.base_legal}`),
      el("a", { class: "btn", href: `lote.html?id=${encodeURIComponent(lote.id)}` }, "Abrir lote"),
    );
    resultado.hidden = false;
  }
}
