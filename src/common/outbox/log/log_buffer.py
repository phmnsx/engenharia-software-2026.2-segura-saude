import fcntl
import json
import logging
import os
from pathlib import Path
from typing import Any

import aio_pika

from common.rabbitmqconfig.connection import RabbitMQConnection

logger = logging.getLogger(__name__)

BUFFER_FILE = Path(os.getenv("LOG_BUFFER_PATH", "/tmp/segurasaude_log_buffer.jsonl"))


def append_to_tmp_buffer(payload: dict[str, Any], queue_name: str = "logs_sistema_queue") -> None:
    BUFFER_FILE.parent.mkdir(parents=True, exist_ok=True)
    registro = {"queue_name": queue_name, "payload": payload}
    linha = json.dumps(registro, ensure_ascii=False) + "\n"

    with open(BUFFER_FILE, "a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(linha)
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _pop_all_from_tmp_buffer() -> list[dict[str, Any]]:
    if not BUFFER_FILE.exists():
        return []

    with open(BUFFER_FILE, "r+", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.seek(0)
            linhas = f.readlines()
            f.seek(0)
            f.truncate()
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    itens: list[dict[str, Any]] = []
    for linha in linhas:
        linha = linha.strip()
        if not linha:
            continue
        try:
            itens.append(json.loads(linha))
        except json.JSONDecodeError:
            logger.warning("[OutboxBuffer] Linha inválida ignorada em %s: %s", BUFFER_FILE, linha)
    return itens


async def publish_confirmed_to_queue(queue_name: str, payload: dict[str, Any]) -> None:
    conn_manager = RabbitMQConnection()
    channel = await conn_manager.get_channel()
    await channel.declare_queue(queue_name, durable=True)

    msg_id = str(payload.get("event_id") or payload.get("id") or "")
    corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    mensagem = aio_pika.Message(
        body=corpo,
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        message_id=msg_id or None,
    )
    # Com channel.set_qos já configurado no RabbitMQConnection, a publicação aguarda confirmação do broker.
    await channel.default_exchange.publish(mensagem, routing_key=queue_name)


async def flush_log_buffer() -> int:
    """Reenvia registros salvos no buffer /tmp; mantém apenas os que ainda falharem."""
    pendentes = _pop_all_from_tmp_buffer()
    if not pendentes:
        return 0

    enviados = 0
    restantes: list[dict[str, Any]] = []

    for idx, item in enumerate(pendentes):
        q_name = item.get("queue_name", "logs_sistema_queue")
        payload = item.get("payload", item)
        try:
            await publish_confirmed_to_queue(q_name, payload)
            enviados += 1
        except Exception as exc:
            logger.warning("[OutboxBuffer] Falha ao esvaziar buffer no item %d: %s", idx, exc)
            restantes.extend(pendentes[idx:])
            break

    for item in restantes:
        append_to_tmp_buffer(
            payload=item.get("payload", item),
            queue_name=item.get("queue_name", "logs_sistema_queue"),
        )

    if enviados:
        logger.info("[OutboxBuffer] %d log(s) reenviado(s) do buffer %s.", enviados, BUFFER_FILE)
    return enviados
