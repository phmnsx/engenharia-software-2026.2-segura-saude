
export const PERFIS = Object.freeze({
  ANALISTA: "ANALISTA",
  DESENVOLVEDOR: "DESENVOLVEDOR",
});

const CHAVE = "segurasaude.sessao";

export function sessao() {
  try {
    const bruto = sessionStorage.getItem(CHAVE);
    const dados = bruto ? JSON.parse(bruto) : null;
    return dados && dados.token ? dados : null;
  } catch (e) {
    return null;
  }
}

export function entrar({ email, role, token }) {
  if (!Object.values(PERFIS).includes(role)) throw new Error("Perfil invalido.");
  const dados = { nome: email, perfil: role, token };
  try {
    sessionStorage.setItem(CHAVE, JSON.stringify(dados));
  } catch (e) {
  }
  return dados;
}

export function token() {
  const s = sessao();
  return s ? s.token : null;
}

export function sair() {
  try {
    sessionStorage.removeItem(CHAVE);
  } catch (e) {
  }
  window.location.href = "index.html";
}

export function exigirPerfil(permitidos) {
  const s = sessao();
  if (!s) {
    window.location.href = "index.html";
    return null;
  }
  if (!permitidos.includes(s.perfil)) {
    window.location.href = "dashboard.html?negado=1";
    return null;
  }
  return s;
}
