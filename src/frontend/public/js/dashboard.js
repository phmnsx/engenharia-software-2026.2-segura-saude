import { PERFIS, exigirPerfil } from "./auth.js";
import { listarLotes, obterMatriz } from "./api.js";
import { el, limpar, mostrarAlerta, formatarData, montarSidebar, NIVEIS, badgeNivel } from "./ui.js";
import { iniciarAtualizacaoAutomatica, criarDetectorDeMudanca } from "./polling.js";

const LIMITE_LOTES = 500;
const matrizesPorLote = new Map();

const s = exigirPerfil([PERFIS.ANALISTA, PERFIS.DESENVOLVEDOR]);
if (s) iniciar(s);

let lotesEnriquecidos = [];
const mudou = criarDetectorDeMudanca();
let erroExibido = false;

async function iniciar(sessao) {
  montarSidebar("dashboard", sessao);
  const alerta = document.getElementById("alerta");
  if (new URLSearchParams(window.location.search).get("negado")) {
    mostrarAlerta(alerta, "aviso", "Seu perfil não tem acesso a essa funcionalidade.");
  }
  configurarFiltros();
  await carregar(alerta);
  // fix-2: lotes e matrizes chegam de forma assíncrona; atualiza sozinho a cada 2 s.
  iniciarAtualizacaoAutomatica(() => carregar(alerta));
}

async function carregar(alerta) {
  try {
    const lotes = await listarLotes(LIMITE_LOTES);
    await carregarMatrizesPendentes(lotes);
    const enriquecidos = lotes.map((l) => ({
      ...l,
      nivel_risco: matrizesPorLote.get(l.id)?.nivel_risco ?? null,
    }));
    if (erroExibido) {
      mostrarAlerta(alerta, "", "");
      erroExibido = false;
    }
    if (!mudou(enriquecidos)) return;
    lotesEnriquecidos = enriquecidos;
    preencherKpis(lotes);
    aplicarFiltros();
  } catch (e) {
    mostrarAlerta(alerta, "erro", e.message);
    erroExibido = true;
    if (!lotesEnriquecidos.length) {
      preencherTabela([]);
      renderMatriz([]);
    }
  }
}

async function carregarMatrizesPendentes(lotes) {
  const pendentes = lotes.filter((l) => !matrizesPorLote.has(l.id));
  const resultados = await Promise.allSettled(pendentes.map((l) => obterMatriz(l.id)));
  resultados.forEach((r, idx) => {
    if (r.status === "fulfilled" && r.value) {
      matrizesPorLote.set(pendentes[idx].id, r.value);
    }
  });
}

function configurarFiltros() {
  const selRisco = document.getElementById("filtro-risco");
  const btnLimpar = document.getElementById("btn-limpar-filtros");

  selRisco.addEventListener("change", aplicarFiltros);
  btnLimpar.addEventListener("click", () => {
    selRisco.value = "";
    aplicarFiltros();
  });
}

function aplicarFiltros() {
  const riscoVal = document.getElementById("filtro-risco").value;
  const risco = riscoVal === "" ? null : Number(riscoVal);

  const filtrados = lotesEnriquecidos.filter((l) => risco === null || l.nivel_risco === risco);

  preencherTabela(filtrados);
  renderMatriz(filtrados.filter((l) => l.nivel_risco !== null));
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
        el("td", {}, l.nivel_risco !== null ? badgeNivel(l.nivel_risco) : "—"),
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
