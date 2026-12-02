#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Restore dos bancos PostgreSQL do SeguraSaúde a partir de um backup gerado
# por scripts/backup_volumes.sh (Seção 11 / LQ05 / R05).
#
# Fluxo:
#   1. Verifica a integridade dos dumps (SHA256SUMS) — aborta se algo mudou.
#   2. Pede confirmação explícita (operação destrutiva), a menos que --yes.
#   3. Para os serviços de aplicação, para não haver escrita durante o restore.
#   4. Para cada banco: recria o database vazio e aplica o dump (pg_restore).
#      O banco é recriado em vez de usar --clean porque o log-db é append-only
#      (triggers bloqueiam DELETE/TRUNCATE).
#   5. Sobe novamente os serviços de aplicação.
#
# Uso:
#   ./scripts/restore_volumes.sh <diretorio_do_backup> [--yes]
#
# Pré-requisito: os containers de banco precisam estar em execução
# (docker compose up -d metadados-db log-db api-outbox-db matriz-outbox-db).
# -----------------------------------------------------------------------------
set -euo pipefail

BANCOS=(
  "metadados-db:segurasaude:app_admin"
  "log-db:segurasaude_logs:log_admin"
  "api-outbox-db:segurasaude_outbox:outbox_admin"
  "matriz-outbox-db:segurasaude_outbox:outbox_admin"
)

# Serviços que escrevem nos bancos: ficam parados durante o restore.
SERVICOS_APLICACAO=(nginx gateway-1 gateway-2 gateway-3 matriz-service log-service)

uso() {
  echo "Uso: $0 <diretorio_do_backup> [--yes]" >&2
  exit 2
}

[[ $# -ge 1 ]] || uso
ORIGEM="$1"
CONFIRMADO="${2:-}"

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

if [[ ! -f "$ORIGEM/SHA256SUMS" ]]; then
  echo "[restore] ERRO: $ORIGEM/SHA256SUMS não encontrado. Diretório de backup inválido." >&2
  exit 1
fi

echo "[restore] verificando integridade dos dumps..."
(cd "$ORIGEM" && sha256sum -c --quiet SHA256SUMS)
echo "[restore] integridade OK."

if [[ "$CONFIRMADO" != "--yes" ]]; then
  echo "[restore] ATENÇÃO: os bancos atuais serão APAGADOS e substituídos pelo backup em:"
  echo "          $ORIGEM"
  read -r -p "Digite 'restaurar' para continuar: " resposta
  if [[ "$resposta" != "restaurar" ]]; then
    echo "[restore] cancelado."
    exit 1
  fi
fi

# Só mexe nos serviços de aplicação que estão rodando agora; eles voltam no fim.
EM_EXECUCAO="$(docker compose ps --services --status running)"
PARADOS=()
for servico in "${SERVICOS_APLICACAO[@]}"; do
  if grep -qx "$servico" <<< "$EM_EXECUCAO"; then
    PARADOS+=("$servico")
  fi
done

if [[ ${#PARADOS[@]} -gt 0 ]]; then
  echo "[restore] parando serviços de aplicação: ${PARADOS[*]}"
  docker compose stop "${PARADOS[@]}"
fi

for entrada in "${BANCOS[@]}"; do
  IFS=":" read -r servico banco usuario <<< "$entrada"
  arquivo="$ORIGEM/$servico.dump"

  if [[ ! -f "$arquivo" ]]; then
    echo "[restore] ERRO: dump ausente para $servico ($arquivo)." >&2
    exit 1
  fi

  container="$(docker compose ps -q "$servico")"
  if [[ -z "$container" ]]; then
    echo "[restore] ERRO: serviço '$servico' não está em execução." >&2
    exit 1
  fi

  echo "[restore] $servico: recriando database '$banco'"
  docker exec "$container" dropdb -U "$usuario" --if-exists --force "$banco"
  docker exec "$container" createdb -U "$usuario" "$banco"

  echo "[restore] $servico: aplicando $(basename "$arquivo")"
  docker exec -i "$container" pg_restore -U "$usuario" -d "$banco" --exit-on-error < "$arquivo"
done

if [[ ${#PARADOS[@]} -gt 0 ]]; then
  echo "[restore] subindo serviços de aplicação novamente: ${PARADOS[*]}"
  docker compose start "${PARADOS[@]}"
fi

echo "[restore] concluído."
