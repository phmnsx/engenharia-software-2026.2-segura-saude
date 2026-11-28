import json
import logging
from uuid import uuid4
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

def send_system_log(db: Session, service_name: str, level: str, message: str, context: dict = None):
    """
    Salva um log de sistema na tabela Outbox em vez de fazer HTTP.
    O Worker do Outbox vai ler isso e enviar para o RabbitMQ.
    """
    from common.outbox.models.outbox import OutboxMessage # Importe o modelo onde ele estiver
    
    try:
        msg = OutboxMessage(
            id=str(uuid4()),
            queue_name="logs_auditoria_queue", # ou a fila específica de system logs
            payload={
                "usuario": service_name,
                "acao": f"LOG_{level.upper()}",
                "detalhes": {"message": message, "context": context or {}}
            }
        )
        db.add(msg)
        db.commit()
    except Exception as e:
        logger.error(f"Falha ao criar mensagem no outbox: {e}")
        raise