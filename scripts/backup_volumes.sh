#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Backup dos bancos PostgreSQL do SeguraSaúde (Seção 11 / LQ05 / R05).
#
# Gera um dump lógico (pg_dump -Fc) de cada banco a partir do container em
# execução, sem parar o sistema, e grava um arquivo SHA256SUMS para que o
# restore verifique a integridade antes de aplicar qualquer coisa.
#
# Uso:
#   ./scripts/backup_volumes.sh [diretorio_destino]
#
# Padrão de destino: ./backups/<AAAAMMDD-HHMMSS>/   (ignorado pelo Git)
#
# Segurança:
#   - Nenhuma senha no script: o pg_dump roda DENTRO do container pelo socket
#     local, autenticado como o superusuário do próprio banco.
#   - Arquivos criados com umask 077 (somente o dono lê) — os dumps contêm
#     metadados de saúde e logs de auditoria.
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077

# serviço do compose : banco : usuário administrador
BANCOS=(
  "metadados-db:segurasaude:app_admin"
  "log-db:segurasaude_logs:log_admin"
  "api-outbox-db:segurasaude_outbox:outbox_admin"
  "matriz-outbox-db:segurasaude_outbox:outbox_admin"
)

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESTINO="${1:-$RAIZ/backups/$(date +%Y%m%d-%H%M%S)}"

cd "$RAIZ"
mkdir -p "$DESTINO"

echo "[backup] destino: $DESTINO"

for entrada in "${BANCOS[@]}"; do
  IFS=":" read -r servico banco usuario <<< "$entrada"

  container="$(docker compose ps -q "$servico")"
  if [[ -z "$container" ]]; then
    echo "[backup] ERRO: serviço '$servico' não está em execução (docker compose up -d $servico)." >&2
    exit 1
  fi

  arquivo="$DESTINO/$servico.dump"
  echo "[backup] $servico ($banco) -> $(basename "$arquivo")"
  docker exec "$container" pg_dump -U "$usuario" -d "$banco" -Fc > "$arquivo"

  if [[ ! -s "$arquivo" ]]; then
    echo "[backup] ERRO: dump vazio para $servico." >&2
    exit 1
  fi
done

(cd "$DESTINO" && sha256sum ./*.dump > SHA256SUMS)

echo "[backup] concluído. Integridade registrada em $DESTINO/SHA256SUMS"
