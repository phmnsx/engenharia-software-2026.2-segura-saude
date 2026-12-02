"""
Testes de integração – Endpoint POST /metadados/upload (feat-10a: RF004, RN01).
"""

import json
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
            "metadados-db", "log-db", "api-outbox-db", "matriz-outbox-db",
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


class TestUploadMetadadosArquivos:

    def test_upload_csv_valido_persiste_lote_e_gera_log(self):
        csv_conteudo = (
            "origem,temporalidade,crm_responsavel,tipo_dado,categoria,criptografado,atores_com_acesso\n"
            "tabela_pacientes_csv,5 anos,CRM-SE-10101,CPF,Pessoal,true,medico;analista\n"
            "tabela_exames_csv,20 anos,CRM-SE-20202,Laudo,Sensível,false,medico\n"
        )
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("lote_teste.csv", csv_conteudo.encode("utf-8"), "text/csv")},
            data={
                "nome_lote": "Upload CSV Integracao",
                "base_legal": "Tutela da Saúde",
                "analista_responsavel": "analista_upload",
            },
            timeout=5, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["total_metadados"] == 2
        lote_id = body["id"]

        lote = None
        for _ in range(15):
            get_resp = requests.get(f"{API_URL}/metadados/lotes/{lote_id}", timeout=5, headers=auth_headers("ANALISTA"))
            if get_resp.status_code == 200:
                lote = get_resp.json()
                break
            time.sleep(1)

        assert lote is not None
        assert len(lote["metadados"]) == 2
        assert lote["metadados"][0]["criptografado"] is True

        logs = []
        for _ in range(15):
            log_resp = requests.get(f"{LOG_API_URL}/logs/system?limit=20", timeout=5)
            assert log_resp.status_code == 200
            logs = log_resp.json()
            if any(lote_id in str(l.get("context", {})) for l in logs):
                break
            time.sleep(1)
        assert any(lote_id in str(l.get("context", {})) for l in logs)

    def test_upload_json_valido_persiste_lote(self):
        json_conteudo = json.dumps({
            "nome_lote": "Upload JSON Integracao",
            "base_legal": "Consentimento",
            "metadados": [
                {
                    "origem": "prontuario_json",
                    "temporalidade": "20 anos",
                    "crm_responsavel": "CRM-SE-30303",
                    "tipo_dado": "CID-10",
                    "criptografado": False,
                    "atores_com_acesso": ["medico"],
                }
            ],
        })
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("lote_teste.json", json_conteudo.encode("utf-8"), "application/json")},
            timeout=5, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["nome_lote"] == "Upload JSON Integracao"
        assert body["total_metadados"] == 1

        lote_id = body["id"]
        encontrado = False
        for _ in range(15):
            if requests.get(f"{API_URL}/metadados/lotes/{lote_id}", timeout=5, headers=auth_headers("ANALISTA")).status_code == 200:
                encontrado = True
                break
            time.sleep(1)
        assert encontrado

    def test_upload_csv_sem_base_legal_retorna_400(self):
        csv_conteudo = "origem,temporalidade,crm_responsavel\ntab,5 anos,CRM-1\n"
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("sem_bl.csv", csv_conteudo.encode("utf-8"), "text/csv")},
            timeout=5, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 400

    def test_upload_csv_cabecalho_invalido_retorna_400(self):
        csv_conteudo = "origem,temporalidade\ntab,5 anos\n"
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("cab_errado.csv", csv_conteudo.encode("utf-8"), "text/csv")},
            data={"base_legal": "Consentimento"},
            timeout=5, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 400

    def test_upload_json_malformado_retorna_400(self):
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("malformado.json", b"{ invalido", "application/json")},
            data={"base_legal": "Consentimento"},
            timeout=5, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 400

    def test_upload_acima_de_5mb_retorna_413(self):
        conteudo_grande = b"a" * ((5 * 1024 * 1024) + 1)
        resp = requests.post(
            f"{API_URL}/metadados/upload",
            files={"arquivo": ("grande.csv", conteudo_grande, "text/csv")},
            data={"base_legal": "Consentimento"},
            timeout=15, headers=auth_headers("ANALISTA"),
        )
        assert resp.status_code == 413
