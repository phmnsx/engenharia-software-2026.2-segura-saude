import { PERFIS, exigirPerfil } from "./auth.js";
import { listarLotes, obterMatriz } from "./api.js";
import { el, limpar, mostrarAlerta, formatarData, montarSidebar, NIVEIS, badgeNivel } from "./ui.js";

const s = exigirPerfil([PERFIS.ANALISTA, PERFIS.DESENVOLVEDOR]);
if (s) iniciar(s);

let lotesEnriquecidos = [];

async function iniciar(sessao) {
  montarSidebar("dashboard", sessao);
  const alerta = document.getElementById("alerta");
  if (new URLSearchParams(window.location.search).get("negado")) {
    mostrarAlerta(alerta, "aviso", "Seu perfil não tem acesso a essa funcionalidade.");
  }
  configurarFiltros();
  try {
    const lotes = await listarLotes(50);
    preencherKpis(lotes);
    const matrizesPorLote = await carregarMatrizes(lotes.slice(0, 10));
    lotesEnriquecidos = lotes.map((l) => ({
      ...l,
      nivel_risco: matrizesPorLote.get(l.id)?.nivel_risco || "",
      categorias: extrairCategorias(l),
    }));
    popularFiltroCategorias(lotesEnriquecidos);
    aplicarFiltros();
  } catch (e) {
    mostrarAlerta(alerta, "erro", e.message);
    preencherTabela([]);
    renderMatriz([]);
  }
}

function extrairCategorias(lote) {
  if (Array.isArray(lote.categorias)) return lote.categorias.filter(Boolean);
  if (Array.isArray(lote.metadados)) {
    return [...new Set(lote.metadados.map((m) => m.categoria).filter(Boolean))];
  }
  return lote.categoria ? [lote.categoria] : [];
}

async function carregarMatrizes(lotes) {
  const mapa = new Map();
  const resultados = await Promise.allSettled(lotes.map((l) => obterMatriz(l.id)));
  resultados.forEach((r, idx) => {
    if (r.status === "fulfilled" && r.value) {
      mapa.set(lotes[idx].id, r.value);
    }
  });
  return mapa;
}

function configurarFiltros() {
  const selRisco = document.getElementById("filtro-risco");
  const selCat = document.getElementById("filtro-categoria");
  const btnLimpar = document.getElementById("btn-limpar-filtros");

  selRisco.addEventListener("change", aplicarFiltros);
  selCat.addEventListener("change", aplicarFiltros);
  btnLimpar.addEventListener("click", () => {
    selRisco.value = "";
    selCat.value = "";
    aplicarFiltros();
  });
}

function popularFiltroCategorias(lotes) {
  const selCat = document.getElementById("filtro-categoria");
  const categorias = [...new Set(lotes.flatMap((l) => l.categorias))].sort();
  limpar(selCat);
  selCat.append(el("option", { value: "" }, "Todas"));
  for (const cat of categorias) {
    selCat.append(el("option", { value: cat }, cat));
  }
}

function aplicarFiltros() {
  const risco = document.getElementById("filtro-risco").value;
  const categoria = document.getElementById("filtro-categoria").value;

  const filtrados = lotesEnriquecidos.filter((l) => {
    const okRisco = !risco || l.nivel_risco === risco;
    const okCat = !categoria || l.categorias.includes(categoria);
    return okRisco && okCat;
  });

  preencherTabela(filtrados);
  renderMatriz(filtrados.filter((l) => l.nivel_risco));
}

function preencherKpis(lotes) {
  document.getElementById("kpi-lotes").textContent = String(lotes.length);
  document.getElementById("kpi-metadados").textContent = String(lotes.reduce((t, l) => t + (l.total_metadados || 0), 0));
  document.getElementById("kpi-ultimo").textContent = lotes.length ? formatarData(lotes[0].data_criacao) : "—";
}

function preencherTabela(lotes) {
  const alvo = document.getElementById("lotes");
  limpar(alvo);
  if (!lotes.length) {
    alvo.append(el("div", { class: "vazio" }, "Nenhum lote encontrado para os filtros selecionados."));
    return;
  }
  const corpo = el("tbody");
  for (const l of lotes) {
    corpo.append(
      el("tr", {},
        el("td", {}, el("a", { href: `lote.html?id=${encodeURIComponent(l.id)}` }, l.nome_lote)),
        el("td", {}, l.base_legal),
        el("td", {}, l.analista_responsavel || "—"),
        el("td", {}, l.nivel_risco ? badgeNivel(l.nivel_risco) : "—"),
        el("td", {}, String(l.total_metadados)),
        el("td", {}, formatarData(l.data_criacao)),
      ),
    );
  }
  alvo.append(
    el("table", {},
      el("thead", {}, el("tr", {}, ...["Lote", "Base legal", "Analista", "Risco", "Metadados", "Criado em"].map((h) => el("th", { scope: "col" }, h)))),
      corpo,
    ),
  );
}

function renderMatriz(itensComRisco) {
  const alvo = document.getElementById("matriz");
  limpar(alvo);
  if (!itensComRisco.length) {
    alvo.append(el("div", { class: "vazio" }, "Matriz ainda não calculada para os lotes exibidos."));
    return;
  }
  const grade = el("div", { class: "matriz", role: "list" });
  for (const n of NIVEIS) {
    const qtd = itensComRisco.filter((m) => m.nivel_risco === n.valor).length;
    grade.append(el("div", { class: `celula ${n.chave}`, role: "listitem" }, el("div", { class: "n" }, String(qtd)), el("div", {}, n.rotulo)));
  }
  alvo.append(grade);
}
