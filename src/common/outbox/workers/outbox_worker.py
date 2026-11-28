import asyncio
import logging
import os

from common.outbox.db import SessionLocal
from common.outbox.models.outbox import OutboxMessage
from common.rabbitmqconfig.publisher import RabbitMQPublisher

logger = logging.getLogger(__name__)
OUTBOX_POLL_INTERVAL = float(os.getenv("OUTBOX_POLL_INTERVAL", "1.0"))


def _recuperar_mensagens_travadas():
    """Devolve para PENDENTE mensagens que ficaram presas em PROCESSANDO após restart."""
    try:
        with SessionLocal() as db:
            db.query(OutboxMessage).filter(OutboxMessage.status == "PROCESSANDO").update(
                {"status": "PENDENTE"}
            )
            db.commit()
    except Exception as e:
        logger.warning(f"[OUTBOX] Não foi possível recuperar mensagens travadas no startup: {e}")


async def processar_outbox():
    logger.info("[WORKER] Worker do Outbox iniciado...")
    publisher = RabbitMQPublisher()
    _recuperar_mensagens_travadas()

    while True:
        try:
            with SessionLocal() as db:
                # with_for_update(skip_locked=True) evita que múltiplos gateways peguem a mesma mensagem
                mensagens = (
                    db.query(OutboxMessage)
                    .filter(OutboxMessage.status == "PENDENTE")
                    .with_for_update(skip_locked=True)
                    .limit(10)
                    .all()
                )

                for msg in mensagens:
                    msg.status = "PROCESSANDO"
                db.commit()

                mensagens_para_enviar = [(m.id, m.queue_name, m.payload) for m in mensagens]

            for msg_id, queue_name, payload in mensagens_para_enviar:
                try:
                    await publisher.ack_publish(queue_name, payload)

                    with SessionLocal() as db:
                        msg = db.get(OutboxMessage, msg_id)
                        if msg:
                            msg.status = "ENVIADO"
                            db.commit()

                except Exception as e:
                    logger.warning(f"[OUTBOX] Falha ao enviar {msg_id}. Voltando para PENDENTE: {e}")
                    with SessionLocal() as db:
                        msg = db.get(OutboxMessage, msg_id)
                        if msg:
                            msg.status = "PENDENTE"
                            db.commit()

        except asyncio.CancelledError:
            logger.info("[OUTBOX] Worker cancelado.")
            break
        except Exception as e:
            logger.error(f"[OUTBOX] Erro no worker: {e}")

        await asyncio.sleep(OUTBOX_POLL_INTERVAL)
