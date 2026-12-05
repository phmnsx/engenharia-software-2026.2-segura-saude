// Atualização automática das telas (fix-2).
//
// O backend grava lotes, matrizes e logs de forma assíncrona (Outbox + RabbitMQ),
// então os dados aparecem alguns segundos depois da ação do usuário. Este módulo
// consulta a API periodicamente para a tela se atualizar sozinha, sem F5.

export const INTERVALO_ATUALIZACAO_MS = 2000;

// Executa `atualizar` a cada `intervaloMs`. A próxima rodada só é agendada depois
// que a anterior termina (setTimeout encadeado, em vez de um timer de intervalo
// fixo): se a API ficar lenta, as consultas não se acumulam. Retorna uma função
// que interrompe o ciclo.
export function iniciarAtualizacaoAutomatica(atualizar, intervaloMs = INTERVALO_ATUALIZACAO_MS) {
  let ativo = true;

  async function ciclo() {
    if (!ativo) return;
    try {
      await atualizar();
    } catch (e) {
      // Cada tela trata e exibe os próprios erros; o ciclo continua.
    }
    if (ativo) setTimeout(ciclo, intervaloMs);
  }

  setTimeout(ciclo, intervaloMs);
  return () => {
    ativo = false;
  };
}

// Guarda a última versão dos dados exibidos e diz se mudou. Assim a tela só é
// redesenhada quando há novidade, preservando filtros, scroll e formulários.
export function criarDetectorDeMudanca() {
  let ultima = null;
  return (dados) => {
    const atual = JSON.stringify(dados);
    if (atual === ultima) return false;
    ultima = atual;
    return true;
  };
}
