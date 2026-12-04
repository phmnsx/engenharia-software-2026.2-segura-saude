import { PERFIS, exigirPerfil } from "./auth.js";
import { obterLote, obterMatriz } from "./api.js";
import { el, limpar, mostrarAlerta, formatarData, montarSidebar, naoInformado, badgeNivel, NIVEIS } from "./ui.js";
import { iniciarAtualizacaoAutomatica, criarDetectorDeMudanca } from "./polling.js";

const s = exigirPerfil([PERFIS.ANALISTA, PERFIS.DESENVOLVEDOR]);
if (s) iniciar(s);

let metadadosCarregados = [];
const mudou = criarDetectorDeMudanca();
let erroExibido = false;

// ?novo=1: lote e matriz são gravados de forma assíncrona; 404 ou matriz ausente significam "ainda processando".
const LIMITE_ESPERA_MS = 15000;
const recemCriado = new URLSearchParams(window.location.search).get("novo") === "1";
const inicioEspera = Date.now();
const demorando = () => recemCriado && Date.now() - inicioEspera >= LIMITE_ESPERA_MS;
const MSG_DEMORANDO = "O processamento está demorando, tente novamente em instantes.";

async function iniciar(sessao) {
  montarSidebar("dashboard", sessao);
  const alerta = document.getElementById("alerta");
  const id = new URLSearchParams(window.location.search).get("id");
  if (!id) {
    mostrarAlerta(alerta, "erro", "Lote não informado.");
    return;
  }
  configurarFiltros();
  await carregar(id, alerta);
  // fix-2: o lote e a matriz são gravados de forma assíncrona; atualiza sozinho a cada 2 s.
  iniciarAtualizacaoAutomatica(() => carregar(id, alerta));
}

async function carregar(id, alerta) {
  try {
    const [lote, matriz] = await Promise.all([obterLote(id), obterMatriz(id).catch(() => null)]);
    if (erroExibido) {
      mostrarAlerta(alerta, "", "");
      erroExibido = false;
    }
    if (!mudou({ lote, matriz, demorando: demorando() })) return;

    document.getElementById("titulo").textContent = lote.nome_lote;
    renderResumo(lote);
    renderRisco(matriz);

    const riscosPorId = mapearRiscosDetalhes(matriz?.detalhes);
    const detalhesLista = Array.isArray(matriz?.detalhes) ? matriz.detalhes : [];

    metadadosCarregados = (lote.metadados || []).map((m, idx) => {
      const riscoDetalhe = riscosPorId.get(m.id) ?? detalhesLista[idx]?.nivel_risco ?? null;
      return {
        ...m,
        nivel_risco: m.nivel_risco ?? riscoDetalhe,
      };
    });

    renderContadoresRisco(metadadosCarregados);
    popularFiltroCategorias(metadadosCarregados);
    aplicarFiltros();
  } catch (e) {
    if (e.status === 404 && recemCriado) {
      mostrarAlerta(alerta, demorando() ? "aviso" : "info", demorando() ? MSG_DEMORANDO : "Lote em processamento...");
    } else {
      mostrarAlerta(alerta, "erro", e.status === 404 || e.status === 422 ? "Lote não encontrado." : e.message);
    }
    erroExibido = true;
  }
}

function mapearRiscosDetalhes(detalhes) {
  const mapa = new Map();
  if (!Array.isArray(detalhes)) return mapa;
  for (const d of detalhes) {
    const chave = d.metadado_id ?? d.id;
    const nivel = d.nivel_risco ?? d.risco ?? null;
    if (chave != null && nivel !== null) {
      mapa.set(chave, Number(nivel));
    }
  }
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

function popularFiltroCategorias(lista) {
  const selCat = document.getElementById("filtro-categoria");
  const selecionada = selCat.value; // preserva o filtro escolhido entre atualizações automáticas
  const categorias = [...new Set(lista.map((m) => m.categoria).filter(Boolean))].sort();
  limpar(selCat);
  selCat.append(el("option", { value: "" }, "Todas"));
  for (const cat of categorias) {
    selCat.append(el("option", { value: cat }, cat));
  }
  if (categorias.includes(selecionada)) selCat.value = selecionada;
}

function aplicarFiltros() {
  const riscoVal = document.getElementById("filtro-risco").value;
  const risco = riscoVal === "" ? null : Number(riscoVal);
  const categoria = document.getElementById("filtro-categoria").value;

  const filtrados = metadadosCarregados.filter((m) => {
    const okRisco = risco === null || m.nivel_risco === risco;
    const okCat = !categoria || m.categoria === categoria;
    return okRisco && okCat;
  });

  renderMetadados(filtrados);
}

function renderResumo(lote) {
  const alvo = document.getElementById("resumo-corpo");
  limpar(alvo);
  alvo.append(
    el("p", {}, el("strong", {}, "Base legal: "), lote.base_legal),
    el("p", {}, el("strong", {}, "Analista: "), lote.analista_responsavel || "—"),
    el("p", {}, el("strong", {}, "Criado em: "), formatarData(lote.data_criacao)),
  );
}

function renderRisco(matriz) {
  const alvo = document.getElementById("risco");
  limpar(alvo);
  if (!matriz) {
    if (recemCriado) {
      const aviso = demorando();
      alvo.append(el("div", { class: `alerta ${aviso ? "aviso" : "info"}`, role: "status" }, aviso ? MSG_DEMORANDO : "Calculando matriz de risco..."));
    } else {
      alvo.append(el("div", { class: "vazio" }, "Matriz ainda não calculada para este lote."));
    }
    return;
  }
  alvo.append(el("p", {}, badgeNivel(matriz.nivel_risco)), el("p", {}, matriz.recomendacao_acao), el("p", { class: "dica" }, `Calculada em ${formatarData(matriz.data_hora)}`));
}

function renderContadoresRisco(lista) {
  const alvo = document.getElementById("contadores-risco");
  limpar(alvo);
  const grade = el("div", { class: "matriz", role: "list" });
  for (const n of NIVEIS) {
    const qtd = lista.filter((m) => m.nivel_risco === n.valor).length;
    grade.append(
      el("div", { class: `celula ${n.chave}`, role: "listitem", "data-nivel": String(n.valor) },
        el("div", { class: "n" }, String(qtd)),
        el("div", {}, n.rotulo),
      ),
    );
  }
  alvo.append(grade);
}

function renderMetadados(lista) {
  const alvo = document.getElementById("metadados");
  limpar(alvo);
  if (!lista.length) {
    alvo.append(el("div", { class: "vazio" }, "Nenhum metadado encontrado para os filtros selecionados."));
    return;
  }
  const corpo = el("tbody");
  for (const m of lista) {
    corpo.append(
      el("tr", {},
        el("td", {}, m.origem),
        el("td", {}, m.temporalidade),
        el("td", {}, m.crm_responsavel),
        el("td", {}, naoInformado(m.tipo_dado)),
        el("td", {}, naoInformado(m.categoria)),
        el("td", {}, naoInformado(m.base_legal)),
        el("td", {}, m.nivel_risco !== null ? badgeNivel(m.nivel_risco) : naoInformado(null)),
        el("td", {}, m.criptografado ? "Sim" : el("span", { class: "nao-informado" }, "Não")),
        el("td", {}, m.atores_com_acesso.length ? m.atores_com_acesso.join(", ") : naoInformado(null)),
      ),
    );
  }
  const cab = ["Origem", "Temporalidade", "CRM", "Tipo", "Categoria", "Base legal", "Risco", "Criptografado", "Atores com acesso"];
  alvo.append(el("table", {}, el("thead", {}, el("tr", {}, ...cab.map((h) => el("th", { scope: "col" }, h)))), corpo));
}
