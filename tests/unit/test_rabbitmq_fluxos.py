import json
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from src.common.rabbitmqconfig.consumer import RabbitMQConsumer
from src.common.rabbitmqconfig.publisher import RabbitMQPublisher
from app.servico_metadados import ingerir_lote_metadados
from src.log_service.app.main import _processar_log_da_fila, _processar_system_log_da_fila


@pytest.mark.asyncio
async def test_consumer_envia_json_invalido_para_dlq():
    consumer = RabbitMQConsumer()
    message = MagicMock()
    message.body = b"{nao-eh-json"
    message.nack = AsyncMock()
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=None)
    cm.__aexit__ = AsyncMock(return_value=None)
    message.process.return_value = cm

    callback = AsyncMock()
    with patch.object(consumer, "_enviar_para_dlq", new_callable=AsyncMock) as mock_dlq:
        await consumer._processar_mensagem(message, callback, fila="fila_teste")

    callback.assert_not_called()
    mock_dlq.assert_awaited_once_with(message, "fila_teste")
    message.nack.assert_awaited_once_with(requeue=False)


@pytest.mark.asyncio
async def test_consumer_erro_transitorio_reenfileira_apenas_uma_vez():
    consumer = RabbitMQConsumer()
    callback = AsyncMock(side_effect=RuntimeError("db temporariamente fora"))

    for redelivered, expected_requeue in [(False, True), (True, False)]:
        message = MagicMock()
        message.body = json.dumps({"id_msg": "1", "data": {}}).encode()
        message.redelivered = redelivered
        message.nack = AsyncMock()
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=None)
        cm.__aexit__ = AsyncMock(return_value=None)
        message.process.return_value = cm

        with patch.object(consumer, "_enviar_para_dlq", new_callable=AsyncMock) as mock_dlq:
            await consumer._processar_mensagem(message, callback, fila="fila_teste")
            if expected_requeue:
                mock_dlq.assert_not_called()
            else:
                mock_dlq.assert_awaited_once_with(message, "fila_teste")
        message.nack.assert_awaited_once_with(requeue=expected_requeue)


@pytest.mark.asyncio
async def test_publisher_cria_mensagens_para_filas_corretas():
    publisher = RabbitMQPublisher()

    msg_audit = await publisher.create_log_msg("usr1", "ACAO", {"actor_role": "ANALISTA"})
    msg_sys = await publisher.create_system_log_msg("matriz-service", "INFO", "ok")
    msg_mat = await publisher.create_matriz_msg("lote-1", "matriz-1")

    assert msg_audit.queue_name == "logs_auditoria_queue"
    assert msg_sys.queue_name == "logs_sistema_queue"
    assert msg_mat.queue_name == "matriz_calculo_queue"
    assert msg_mat.payload["id_lote"] == "lote-1"


def test_ingerir_lote_metadados_desempacota_envelope_e_agenda_calculo():
    envelope = {
        "id_msg": "msg-123",
        "data": {
            "id_lote": "lote-123",
            "nome_lote": "Lote Envelope",
            "base_legal": "Consentimento",
            "analista_responsavel": "ana",
            "metadados": [
                {
                    "origem": "tab_pacientes",
                    "temporalidade": "5 anos",
                    "crm_responsavel": "CRM-SE-1",
                }
            ],
        },
    }

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [None, {"id": "lote-123"}]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    mock_session = MagicMock()

    with patch("app.servico_metadados.get_connection") as mock_get_conn, \
         patch("app.servico_metadados.SessionLocal") as mock_session_cls, \
         patch("app.servico_metadados.send_system_log") as mock_sys_log:
        mock_get_conn.return_value.__enter__.return_value = mock_conn
        mock_session_cls.return_value.__enter__.return_value = mock_session

        res = ingerir_lote_metadados(envelope)

    assert res == {"id": "lote-123", "total_metadados": 1}
    assert mock_conn.commit.called
    assert mock_sys_log.called
    assert mock_session.add.called
    outbox_msg = mock_session.add.call_args[0][0]
    assert outbox_msg.queue_name == "matriz_calculo_queue"
    assert outbox_msg.payload["id_lote"] == "lote-123"


@pytest.mark.asyncio
async def test_log_service_preserva_campos_audit_e_processa_system_log():
    audit_envelope = {
        "id_msg": "msg-1",
        "data": {
            "usuario": "dev_01",
            "acao": "REVISAO",
            "detalhes": {
                "event_id": "evt-999",
                "actor_id": "dev_01",
                "actor_role": "DESENVOLVEDOR",
                "action": "REVISAO",
                "resource": "lote_x",
                "status": "SUCCESS",
                "details": {"motivo": "Teste"},
            },
        },
    }
    sys_envelope = {
        "id_msg": "sys-1",
        "data": {
            "event_id": "evt-sys-1",
            "service_name": "matriz-service",
            "level": "INFO",
            "message": "Calculado",
            "context": {"lote_id": "1"},
        },
    }

    with patch("src.log_service.app.main._inserir_audit_log", return_value={"id": 1}) as mock_audit, \
         patch("src.log_service.app.main._inserir_system_log", return_value={"id": 2}) as mock_sys:
        await _processar_log_da_fila(audit_envelope)
        await _processar_system_log_da_fila(sys_envelope)

    audit_arg = mock_audit.call_args[0][0]
    assert audit_arg["event_id"] == "evt-999"
    assert audit_arg["actor_role"] == "DESENVOLVEDOR"
    assert audit_arg["resource"] == "lote_x"

    sys_arg = mock_sys.call_args[0][0]
    assert sys_arg["event_id"] == "evt-sys-1"
    assert sys_arg["service_name"] == "matriz-service"
    assert sys_arg["level"] == "INFO"
