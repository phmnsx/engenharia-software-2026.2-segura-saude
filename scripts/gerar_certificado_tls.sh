#!/bin/sh
# -----------------------------------------------------------------------------
# Gera o certificado TLS autoassinado do Nginx de entrada (dev/demo) — chore-2b,
# ASR02, CQ02.
#
# Executado AUTOMATICAMENTE pelo serviço "certs" do compose.yml na primeira
# subida (docker compose up): se o certificado já existir, não faz nada.
# Também pode ser rodado à mão, por exemplo para trocar o certificado:
#   ./scripts/gerar_certificado_tls.sh --force
#
# Saída: $CERTS_DIR/server.crt e server.key
#   (padrão: infra/nginx/certs/, pasta ignorada pelo Git — a chave privada
#    NUNCA é versionada; cada ambiente gera a sua).
#
# Shell POSIX (sh): roda tanto no container alpine quanto no Git Bash/Linux.
# -----------------------------------------------------------------------------
set -eu

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DESTINO="${CERTS_DIR:-$RAIZ/infra/nginx/certs}"
CRT="$DESTINO/server.crt"
KEY="$DESTINO/server.key"

if [ -s "$CRT" ] && [ -s "$KEY" ] && [ "${1:-}" != "--force" ]; then
  echo "[tls] certificado já existe em $DESTINO (use --force para gerar outro)."
  exit 0
fi

mkdir -p "$DESTINO"

# No Git Bash (Windows), impede só a conversão de "/CN=..." em caminho do
# Windows, mantendo a conversão dos demais caminhos. Ignorado no Linux.
export MSYS2_ARG_CONV_EXCL="/CN="

openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
  -keyout "$KEY" -out "$CRT" \
  -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"

# Chave só para o dono (o master do Nginx a lê como root dentro do container).
chmod 644 "$CRT"
chmod 600 "$KEY"

echo "[tls] certificado gerado em $DESTINO (válido por 365 dias, CN=localhost)."
