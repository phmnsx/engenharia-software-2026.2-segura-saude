import logging
from uuid import uuid4
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def send_system_log(db: Session, service_name: str, level: str, message: str, context: dict = None):
    """
    Salva um log de sistema na tabela Outbox em vez de fazer HTTP.
    O Worker do Outbox vai ler isso e enviar para o RabbitMQ.
    """
    from common.outbox.models.outbox import OutboxMessage

    try:
        msg = OutboxMessage(
            id=str(uuid4()),
            queue_name="logs_sistema_queue",
            payload={
                "event_id": str(uuid4()),
                "service_name": service_name,
                "level": level.upper(),
                "message": message,
                "context": context or {},
            },
        )
        db.add(msg)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Falha ao criar mensagem no outbox: {e}")
        raise
