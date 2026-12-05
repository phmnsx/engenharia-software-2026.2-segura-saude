import asyncio
import json
import os
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from common.outbox.log import log_buffer
from common.rabbitmqconfig.consumer import RabbitMQConsumer


@pytest.mark.asyncio
async def test_fallback_tmp_e_esvaziamento(tmp_path, monkeypatch):
    buffer_path = tmp_path / "buffer_9b.jsonl"
    monkeypatch.setattr(log_buffer, "BUFFER_FILE", buffer_path)

    payload = {
        "event_id": "evt-9b-001",
        "service_name": "api-gateway",
        "level": "ERROR",
        "message": "Falha simulada com broker fora",
    }

    log_buffer.append_to_tmp_buffer(payload, queue_name="logs_sistema_queue")

    assert buffer_path.exists()
    linhas = buffer_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(linhas) == 1
    assert json.loads(linhas[0])["payload"]["event_id"] == "evt-9b-001"

    enviados = []

    async def _fake_publish(queue_name, p):
        enviados.append((queue_name, p["event_id"]))

    with patch.object(
        log_buffer,
        "publish_confirmed_to_queue",
        new=AsyncMock(side_effect=_fake_publish),
    ):
        qtd = await log_buffer.flush_log_buffer()

    assert qtd == 1
    assert enviados == [("logs_sistema_queue", "evt-9b-001")]
    assert buffer_path.read_text(encoding="utf-8") == ""


@pytest.mark.asyncio
async def test_entrega_ponta_a_ponta_fila_rabbitmq():
    if os.getenv("RUN_E2E_RABBITMQ") != "1":
        pytest.skip("Defina RUN_E2E_RABBITMQ=1 com o RabbitMQ rodando para executar o E2E.")

    fila_teste = f"logs_sistema_e2e_{uuid4().hex[:8]}"
    event_id = str(uuid4())
    payload = {
        "event_id": event_id,
        "service_name": "api-gateway",
        "level": "INFO",
        "message": "Teste E2E feat-9b pela fila",
    }

    recebido = asyncio.Event()
    resultado = {}

    async def _callback(data: dict):
        resultado.update(data)
        recebido.set()

    consumer = RabbitMQConsumer()
    consumer_task = asyncio.create_task(consumer._iniciar_consumo(_callback, fila_teste))

    try:
        await asyncio.sleep(1)
        await log_buffer.publish_confirmed_to_queue(fila_teste, payload)

        await asyncio.wait_for(recebido.wait(), timeout=10.0)
        assert resultado["event_id"] == event_id
        assert resultado["service_name"] == "api-gateway"
    finally:
        consumer_task.cancel()
        try:
            await consumer_task
        except asyncio.CancelledError:
            pass
