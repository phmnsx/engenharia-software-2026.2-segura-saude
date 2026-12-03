"""
Testes de integração – Extração do banco sintético hospitalar e resiliência CQ03
(feat-10b e feat-10c: RF006, ASR03, D01, CQ03).
"""

import os
import subprocess
import time

import pytest
import requests

from tests.auth_helper import auth_headers

API_URL = os.getenv("API_URL", "http://localhost:8082")
LOG_API_URL = os.getenv("LOG_API_URL", "http://localhost:8005")


@pytest.fixture(scope="module", autouse=True)
def ensure_services_running():
    subprocess.run(
        ["docker", "compose", "down", "-v", "--remove-orphans"],
        check=False,
    )
    subprocess.run(
        [
            "docker", "compose", "up", "-d", "--wait",
            "metadados-db", "log-db", "hospital-db", "api-outbox-db", "matriz-outbox-db",
            "rabbitmq", "log-service", "matriz-service", "gateway-1",
        ],
        check=True,
    )
    for _ in range(15):
        try:
            if requests.get(f"{API_URL}/health", timeout=2).status_code == 200:
                break
        except requests.ConnectionError:
            pass
        time.sleep(2)

    yield

    subprocess.run(
        ["docker", "compose", "down", "-v", "--remove-orphans"],
        check=False,
    )


class TestExtracaoBancoSintetico:

    def test_extracao_banco_sintetico_com_sucesso(self):
        """Extrai o dicionário de dados do hospital-db e persiste LoteMetadados atomicamente."""
        resp = requests.post(
            f"{API_URL}/extracao/banco-sintetico",
            json={
                "nome_lote": "Extração Hospitalar Integracao",
                "base_legal": "Tutela da Saúde",
                "analista_responsavel": "analista_extracao",
            },
            timeout=10, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 201
        lote = resp.json()
        assert lote["nome_lote"] == "Extração Hospitalar Integracao"
        assert len(lote["metadados"]) >= 10

        origens = {m["origem"] for m in lote["metadados"]}
        assert "prontuarios_clinicos.cid10_diagnostico" in origens
        assert "pacientes_sinteticos.cpf_ficticio" in origens

        get_resp = requests.get(f"{API_URL}/metadados/lotes/{lote['id']}", timeout=5, headers=auth_headers("ANALISTA"))
        assert get_resp.status_code == 200
        assert len(get_resp.json()["metadados"]) == len(lote["metadados"])

        logs = []
        for _ in range(15):
            log_resp = requests.get(f"{LOG_API_URL}/logs/system?limit=20", timeout=5)
            assert log_resp.status_code == 200
            logs = log_resp.json()
            if any(lote["id"] in str(l.get("context", {})) for l in logs):
                break
            time.sleep(1)
        assert any(lote["id"] in str(l.get("context", {})) for l in logs)

    def test_cq03_credenciais_invalidas_retorna_502_sem_lote_parcial(self):
        """Credenciais erradas devem abortar com HTTP 502, 0 lotes parciais e log de erro."""
        antes = len(requests.get(f"{API_URL}/metadados/lotes?limit=500", timeout=5, headers=auth_headers("ANALISTA")).json())

        subprocess.run(
            [
                "docker", "compose", "exec", "-T", "hospital-db",
                "psql", "-U", "hospital_admin", "-d", "segurasaude_hospital_sintetico",
                "-c", "ALTER ROLE hospital_reader WITH PASSWORD 'senha_invalida_teste';",
            ],
            check=True,
        )
        try:
            resp = requests.post(
                f"{API_URL}/extracao/banco-sintetico",
                json={
                    "nome_lote": "Extração Credencial Invalida",
                    "base_legal": "Tutela da Saúde",
                },
                timeout=10, headers=auth_headers("ANALISTA"),
            )
            assert resp.status_code == 502
            detail = resp.json()["detail"]
            assert detail["lotes_parciais"] == 0

            depois = len(requests.get(f"{API_URL}/metadados/lotes?limit=500", timeout=5, headers=auth_headers("ANALISTA")).json())
            assert depois == antes
        finally:
            subprocess.run(
                [
                    "docker", "compose", "exec", "-T", "hospital-db", "sh", "-c",
                    "psql -U hospital_admin -d segurasaude_hospital_sintetico "
                    "-c \"ALTER ROLE hospital_reader WITH PASSWORD '$HOSPITAL_READER_PASSWORD';\"",
                ],
                check=False,
            )

    def test_cq03_banco_hospitalar_offline_retorna_503_e_registra_erro(self):
        """Simula banco sintético hospitalar offline (CQ03) e comprova 0 lotes parciais + log de erro."""
        antes = len(requests.get(f"{API_URL}/metadados/lotes?limit=500", timeout=5, headers=auth_headers("ANALISTA")).json())

        subprocess.run(["docker", "compose", "stop", "hospital-db"], check=True)
        try:
            resp = requests.post(
                f"{API_URL}/extracao/banco-sintetico",
                json={
                    "nome_lote": "Extração Banco Offline",
                    "base_legal": "Tutela da Saúde",
                },
                timeout=15, headers=auth_headers("ANALISTA"),
            )
            assert resp.status_code == 503
            detail = resp.json()["detail"]
            assert detail["codigo"] == "CQ03_BANCO_INDISPONIVEL"
            assert detail["lotes_parciais"] == 0

            depois = len(requests.get(f"{API_URL}/metadados/lotes?limit=500", timeout=5, headers=auth_headers("ANALISTA")).json())
            assert depois == antes

            logs = []
            for _ in range(15):
                log_resp = requests.get(f"{LOG_API_URL}/logs/system?limit=20", timeout=5)
                assert log_resp.status_code == 200
                logs = log_resp.json()
                if any(
                    l.get("level") == "ERROR" and "CQ03_BANCO_INDISPONIVEL" in str(l.get("context", {}))
                    for l in logs
                ):
                    break
                time.sleep(1)
            assert any(
                l.get("level") == "ERROR" and "CQ03_BANCO_INDISPONIVEL" in str(l.get("context", {}))
                for l in logs
            )
        finally:
            subprocess.run(["docker", "compose", "start", "hospital-db"], check=False)
