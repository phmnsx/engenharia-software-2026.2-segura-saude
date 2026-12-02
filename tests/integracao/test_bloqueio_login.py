"""
Testes de integração – Bloqueio de conta após 5 falhas consecutivas de login (feat-7b, RF003).

O contador fica no banco compartilhado pelos 3 gateways (api-outbox-db). Como o nginx
alterna entre eles, as requisições abaixo passam por gateways diferentes e provam que a
contagem é única no cluster.

Este módulo sobe e derruba o compose com `down -v` para começar sem estado de bloqueio
e não interferir nos outros testes de login.
"""

import os
import subprocess
import time

import pytest
import requests

from tests.auth_helper import auth_headers

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8080")
ANALISTA = ("analista@segurasaude.local", "Analista@123")
DEV = ("dev@segurasaude.local", "Dev@123")
MAX_FALHAS = 5


@pytest.fixture(scope="module", autouse=True)
def ensure_gateway_running():
    subprocess.run(["docker", "compose", "down", "-v", "--remove-orphans"], check=False)
    subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "gateway-1", "gateway-2", "gateway-3", "nginx"],
        check=True,
    )
    yield
    subprocess.run(["docker", "compose", "down", "-v", "--remove-orphans"], check=False)


def _login(email: str, senha: str) -> requests.Response:
    return requests.post(
        f"{GATEWAY_URL}/auth/login",
        json={"email": email, "password": senha},
        timeout=5,
    )


def test_sucesso_zera_a_contagem_de_falhas():
    email, senha = DEV
    for _ in range(MAX_FALHAS - 1):
        assert _login(email, "errada").status_code == 401
    assert _login(email, senha).status_code == 200

    # Após o sucesso a contagem recomeça: mais 4 falhas ainda não bloqueiam.
    for _ in range(MAX_FALHAS - 1):
        assert _login(email, "errada").status_code == 401
    assert _login(email, senha).status_code == 200


def test_cinco_falhas_bloqueiam_e_senha_correta_retorna_429():
    email, senha = ANALISTA
    for _ in range(MAX_FALHAS):
        assert _login(email, "errada").status_code == 401

    resp = _login(email, senha)  # senha CORRETA, mas a conta está bloqueada
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) > 0
    assert "access_token" not in resp.text


def test_bloqueio_de_um_usuario_nao_afeta_outro():
    # O analista já está bloqueado pelo teste anterior; o desenvolvedor continua entrando.
    assert _login(*DEV).status_code == 200


def test_bloqueio_fica_registrado_no_audit_log():
    """O evento de bloqueio chega ao Serviço de Log pelo Outbox/RabbitMQ (assíncrono)."""
    achou = False
    for _ in range(20):
        logs = requests.get(f"{GATEWAY_URL}/logs/audit?limit=200", timeout=5, headers=auth_headers("DESENVOLVEDOR", GATEWAY_URL)).json()
        achou = any(
            l.get("action") == "LOGIN"
            and l.get("status") == "DENIED"
            and (l.get("details") or {}).get("motivo") == "conta_bloqueada_agora"
            for l in logs
        )
        if achou:
            break
        time.sleep(1)
    assert achou, "Evento LOGIN/DENIED com motivo conta_bloqueada_agora não apareceu no Audit Log."
