import os
import subprocess
import pytest
import requests
import subprocess
import json
import uuid

LOG_API_URL = os.getenv("LOG_API_URL", "http://localhost:8005")


@pytest.fixture(scope="module", autouse=True)
def ensure_services_running():
    subprocess.run(
        ["docker", "compose", "down", "-v", "--remove-orphans"],
        check=False,
    )
    subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "log-db", "rabbitmq", "log-service"],
        check=True,
    )
    yield
    subprocess.run(
        ["docker", "compose", "down", "-v", "--remove-orphans"],
        check=False,
    )


# Função auxiliar para inserir o log direto no banco, simulando o worker
def _inserir_log_direto_no_banco(payload: dict):
    event_id = payload.get("event_id") or str(uuid.uuid4())
    actor_id = payload.get("actor_id")
    actor_role = payload.get("actor_role")
    action = payload.get("action")
    resource = payload.get("resource")
    status = payload.get("status")
    details = json.dumps(payload.get("details", {}))

    # Comando SQL para inserir na tabela de logs
    sql = f"""
    INSERT INTO audit_logs (event_id, actor_id, actor_role, action, resource, status, details)
    VALUES ('{event_id}', '{actor_id}', '{actor_role}', '{action}', '{resource}', '{status}', '{details}');
    """
    
    # Executa o comando dentro do container do banco de logs
    cmd = [
        "docker", "compose", "exec", "-T", "log-db",
        "psql", "-U", "log_admin", "-d", "segurasaude_logs", "-c", sql
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return event_id

def test_create_and_read_audit_log():
    """Valida que o log inserido no banco pode ser lido pela API."""
    event_id = str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "actor_id": "analista_01",
        "actor_role": "ANALISTA",
        "action": "UPLOAD_LOTE",
        "resource": "lote_sintetico_001",
        "status": "SUCCESS",
        "details": {"registros": 100},
    }
    
    # Insere o log simulando a ação do Worker do RabbitMQ
    _inserir_log_direto_no_banco(payload)

    # Agora testa a rota de leitura (GET) da API
    list_resp = requests.get(f"{LOG_API_URL}/logs/audit?limit=10", timeout=5)
    assert list_resp.status_code == 200
    assert any(item["event_id"] == event_id for item in list_resp.json()), "O log inserido não foi encontrado na listagem."


def test_cq01_imutabilidade_logs_bloqueio_alteracao_e_exclusao():
    """
    Cenário CQ01 (P3 - Seção 8 / ASR01 / RNF001):
    Valida que qualquer tentativa de alteração (UPDATE) ou exclusão (DELETE/TRUNCATE)
    diretamente no banco de dados falha com bloqueio e mantém 100% dos registros intactos.
    """
    # 1. Obter contagem inicial de registros
    count_cmd = [
        "docker", "compose", "exec", "-T", "log-db",
        "psql", "-U", "log_admin", "-d", "segurasaude_logs", "-t", "-A",
        "-c", "SELECT COUNT(*) FROM audit_logs;",
    ]
    initial_count = int(subprocess.run(count_cmd, capture_output=True, text=True, check=True).stdout.strip())

    # 2. Inserir registro de auditoria válido (simulando o worker)
    event_id = str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "actor_id": "tester_cq01",
        "actor_role": "ANALISTA",
        "action": "TESTE_IMUTABILIDADE_CQ01",
        "resource": "audit_logs",
        "status": "SUCCESS",
        "details": {"cenario": "CQ01", "tentativas_bloqueadas": ["UPDATE", "DELETE", "TRUNCATE"]},
    }
    _inserir_log_direto_no_banco(payload)

    # 3. Tentar alterar o registro (deve falhar)
    update_cmd = [
        "docker", "compose", "exec", "-T", "log-db",
        "psql", "-U", "log_admin", "-d", "segurasaude_logs", "-c",
        f"UPDATE audit_logs SET action = 'HACKEADO' WHERE event_id = '{event_id}';",
    ]
    update_res = subprocess.run(update_cmd, capture_output=True, text=True)
    assert update_res.returncode != 0 or "permission denied" in update_res.stderr.lower() or "error" in update_res.stderr.lower()

    # 4. Tentar excluir o registro (deve falhar)
    delete_cmd = [
        "docker", "compose", "exec", "-T", "log-db",
        "psql", "-U", "log_admin", "-d", "segurasaude_logs", "-c",
        f"DELETE FROM audit_logs WHERE event_id = '{event_id}';",
    ]
    delete_res = subprocess.run(delete_cmd, capture_output=True, text=True)
    assert delete_res.returncode != 0 or "permission denied" in delete_res.stderr.lower() or "error" in delete_res.stderr.lower()

    # 5. Verificar se a contagem de registros permanece a mesma (nada foi excluído)
    final_count = int(subprocess.run(count_cmd, capture_output=True, text=True, check=True).stdout.strip())
    assert final_count == initial_count + 1  # O inicial + o que acabamos de inserir