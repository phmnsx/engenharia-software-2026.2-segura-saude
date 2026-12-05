"""
Teste de infraestrutura – Terminação TLS 1.3 no Nginx (chore-2b, ASR02, CQ02).

Critérios:
  1. Nginx atende HTTPS na porta 8443 com ssl_protocols TLSv1.3.
  2. Handshake com TLS 1.2 é recusado pelo servidor.
  3. Handshake com TLS 1.3 tem sucesso, validando o certificado gerado.
  +  O certificado é gerado automaticamente pelo serviço "certs" do compose
     na primeira subida, sem nenhum passo manual, e não é trocado nas seguintes.
"""

import hashlib
import socket
import ssl
import subprocess
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
CERT = RAIZ / "infra" / "nginx" / "certs" / "server.crt"
KEY = RAIZ / "infra" / "nginx" / "certs" / "server.key"
HOST = "localhost"
PORTA_TLS = 8443


def _sha256(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _rodar_servico_certs(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", "run", "--rm", *args, "certs"],
        cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", check=True,
    )


def _contexto(versao_min: ssl.TLSVersion, versao_max: ssl.TLSVersion) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(CERT))
    ctx.minimum_version = versao_min
    ctx.maximum_version = versao_max
    return ctx


def _handshake(ctx: ssl.SSLContext) -> str:
    with socket.create_connection((HOST, PORTA_TLS), timeout=5) as sock:
        with ctx.wrap_socket(sock, server_hostname=HOST) as tls:
            return tls.version()


@pytest.fixture(scope="module", autouse=True)
def nginx_com_tls():
    # Só o "docker compose up": o serviço certs gera o certificado se faltar.
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "nginx"], check=True, cwd=RAIZ)

    for _ in range(15):
        try:
            with socket.create_connection((HOST, PORTA_TLS), timeout=2):
                break
        except OSError:
            time.sleep(2)
    yield


def test_handshake_tls13_tem_sucesso():
    versao = _handshake(_contexto(ssl.TLSVersion.TLSv1_3, ssl.TLSVersion.TLSv1_3))
    assert versao == "TLSv1.3"


def test_handshake_tls12_e_recusado_pelo_servidor():
    # O cliente oferece SOMENTE TLS 1.2; o servidor só aceita 1.3 e recusa.
    # (TLS 1.0/1.1 não são testados aqui porque o próprio OpenSSL do cliente
    # costuma desabilitá-los, e a falha não provaria nada sobre o servidor.)
    ctx = _contexto(ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_2)
    with pytest.raises(ssl.SSLError) as erro:
        _handshake(ctx)
    assert "PROTOCOL_VERSION" in str(erro.value).upper() or "VERSION" in str(erro.value).upper()


def test_https_entrega_a_aplicacao():
    """A aplicação continua acessível pelo canal TLS (rota de health do Nginx)."""
    ctx = _contexto(ssl.TLSVersion.TLSv1_3, ssl.TLSVersion.TLSv1_3)
    with socket.create_connection((HOST, PORTA_TLS), timeout=5) as sock:
        with ctx.wrap_socket(sock, server_hostname=HOST) as tls:
            tls.sendall(b"GET /nginx-health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            resposta = tls.recv(1024).decode()
    assert resposta.startswith("HTTP/1.1 200")


# ── Geração automática do certificado (serviço "certs" do compose) ───────
def test_compose_up_gera_certificado_automaticamente():
    """Depois do docker compose up, o par certificado/chave existe e é válido."""
    assert CERT.is_file() and CERT.stat().st_size > 0
    assert KEY.is_file() and KEY.stat().st_size > 0
    assert "BEGIN CERTIFICATE" in CERT.read_text()
    # A chave privada não é lida pelo teste: no Linux ela pertence ao root com
    # permissão 600 (gerada no container), como deve ser.


def test_servico_certs_gera_na_primeira_subida():
    """Sem certificado (pasta vazia), o serviço certs gera um novo par."""
    # Usa uma pasta temporária DENTRO do container: não mexe no certificado do host.
    resultado = _rodar_servico_certs("-e", "CERTS_DIR=/tmp/primeira-subida")
    assert "certificado gerado" in resultado.stdout


def test_servico_certs_nao_troca_certificado_existente():
    """Nas subidas seguintes o certificado é mantido (idempotente)."""
    antes = (_sha256(CERT), KEY.stat().st_mtime_ns)
    resultado = _rodar_servico_certs()
    assert "já existe" in resultado.stdout
    assert (_sha256(CERT), KEY.stat().st_mtime_ns) == antes
