import asyncio
import json
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Query

from app.db import get_connection
from common.rabbitmqconfig.consumer import RabbitMQConsumer

logger = logging.getLogger(__name__)
consumer = RabbitMQConsumer()


def _inserir_audit_log(dados: dict) -> dict | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_logs
                (event_id, actor_id, actor_role, action, resource, status, details)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING *;
            """,
            (
                str(dados.get("event_id") or uuid4()),
                dados.get("actor_id") or dados.get("usuario", "sistema"),
                dados.get("actor_role", "DESCONHECIDO"),
                dados.get("action") or dados.get("acao", "EVENTO"),
                dados.get("resource", "sistema"),
                dados.get("status", "SUCCESS"),
                json.dumps(dados.get("details") or {}),
            ),
        )
        row = cur.fetchone()
        conn.commit()
    return row


def _inserir_system_log(dados: dict) -> dict | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO system_logs
                (event_id, service_name, level, message, context)
            VALUES (%s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING *;
            """,
            (
                str(dados.get("event_id") or uuid4()),
                dados.get("service_name", "sistema"),
                dados.get("level", "INFO"),
                dados.get("message", ""),
                json.dumps(dados.get("context") or {}),
            ),
        )
        row = cur.fetchone()
        conn.commit()
    return row


async def _processar_log_da_fila(payload: dict):
    """Recebe o envelope do RabbitMQPublisher e grava o AuditLog no banco."""
    data = payload.get("data", {})
    detalhes_envelope = data.get("detalhes") if isinstance(data.get("detalhes"), dict) else {}

    event_id = detalhes_envelope.get("event_id") or data.get("event_id") or payload.get("id_msg")
    if not event_id:
        raise ValueError("Mensagem de audit_log sem event_id/id_msg.")

    details_internos = (
        detalhes_envelope.get("details")
        if isinstance(detalhes_envelope.get("details"), dict)
        else detalhes_envelope
    )

    row = _inserir_audit_log(
        {
            "event_id": event_id,
            "actor_id": detalhes_envelope.get("actor_id") or data.get("actor_id") or data.get("usuario", "sistema"),
            "actor_role": detalhes_envelope.get("actor_role") or data.get("actor_role", "SISTEMA"),
            "action": detalhes_envelope.get("action") or data.get("action") or data.get("acao", "LOG"),
            "resource": detalhes_envelope.get("resource") or data.get("resource", "rabbitmq"),
            "status": detalhes_envelope.get("status") or data.get("status", "SUCCESS"),
            "details": details_internos,
        }
    )

    if row is None:
        logger.info(f"[Idempotência] AuditLog {event_id} já registrado. Ignorando duplicata.")
    else:
        logger.info(f"[Log] AuditLog {event_id} registrado com sucesso.")


async def _processar_system_log_da_fila(payload: dict):
    """Recebe o envelope do RabbitMQPublisher e grava o SystemLog no banco."""
    data = payload.get("data", {})
    event_id = data.get("event_id") or payload.get("id_msg")

    if not event_id:
        raise ValueError("Mensagem de system_log sem event_id/id_msg.")

    row = _inserir_system_log(
        {
            "event_id": event_id,
            "service_name": data.get("service_name") or data.get("usuario", "sistema"),
            "level": data.get("level", "INFO"),
            "message": data.get("message", ""),
            "context": data.get("context") or data.get("detalhes", {}),
        }
    )

    if row is None:
        logger.info(f"[Idempotência] SystemLog {event_id} já registrado. Ignorando duplicata.")
    else:
        logger.info(f"[Log] SystemLog {event_id} registrado com sucesso.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task_audit = asyncio.create_task(
        consumer.iniciar_consumo_logs(_processar_log_da_fila)
    )
    task_system = asyncio.create_task(
        consumer.iniciar_consumo_system_logs(_processar_system_log_da_fila)
    )
    yield
    for task in (task_audit, task_system):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    await consumer.conn_manager.close()


app = FastAPI(title="SeguraSaúde - Log Service", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/logs/audit")
def listar_audit_logs(limit: int = Query(50, ge=1, le=500)):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT %s;",
            (limit,),
        )
        return cur.fetchall()


@app.get("/logs/system")
def listar_logs_sistema(limit: int = Query(50, ge=1, le=500)):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM system_logs ORDER BY timestamp DESC LIMIT %s;",
            (limit,),
        )
        return cur.fetchall()
