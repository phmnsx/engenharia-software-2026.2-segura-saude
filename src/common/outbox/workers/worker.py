import asyncio
import logging
from datetime import datetime, timezone

from common.outbox.log_buffer import append_to_tmp_buffer, flush_log_buffer, publish_confirmed_to_queue

logger = logging.getLogger(__name__)


async def processar_lote_outbox(session_factory, batch_size: int = 50) -> int:
    """
    Lê mensagens não enviadas da tabela OutboxMessage, publica com confirmação
    e cai no buffer /tmp se o broker estiver indisponível.
    """
    from common.outbox.models.outbox import OutboxMessage

    await flush_log_buffer()

    processadas = 0
    with session_factory() as db:
        pendentes = (
            db.query(OutboxMessage)
            .filter(OutboxMessage.sent_at.is_(None))
            .order_by(OutboxMessage.created_at.asc())
            .limit(batch_size)
            .all()
        )

        for msg in pendentes:
            queue_name = getattr(msg, "queue_name", None) or "logs_sistema_queue"
            payload = msg.payload
            try:
                await publish_confirmed_to_queue(queue_name, payload)
                msg.sent_at = datetime.now(timezone.utc)
                db.commit()
                processadas += 1
            except Exception as exc:
                logger.warning(
                    "[OutboxWorker] Falha ao publicar msg=%s na fila=%s: %s. Salvando em /tmp.",
                    getattr(msg, "id", "?"),
                    queue_name,
                    exc,
                )
                append_to_tmp_buffer(payload=payload, queue_name=queue_name)
                db.rollback()
                break

    return processadas


async def rodar_worker_outbox(session_factory, intervalo_segundos: float = 2.0) -> None:
    logger.info("[OutboxWorker] Iniciado (intervalo=%ss).", intervalo_segundos)
    while True:
        try:
            await processar_lote_outbox(session_factory)
        except asyncio.CancelledError:
            logger.info("[OutboxWorker] Encerrado.")
            raise
        except Exception as exc:
            logger.error("[OutboxWorker] Erro inesperado no ciclo: %s", exc)
        await asyncio.sleep(intervalo_segundos)
