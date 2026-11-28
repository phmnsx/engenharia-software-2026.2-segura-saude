import json
import logging
import uuid
from datetime import datetime

import aio_pika

from common.outbox.models.outbox import OutboxMessage

from .connection import RabbitMQConnection

logger = logging.getLogger(__name__)


class RabbitMQPublisher:
    def __init__(self):
        self.conn_manager = RabbitMQConnection()

    async def ack_publish(self, fila: str, mensagem: dict):
        """
        Método interno auxiliar para garantir o Publisher Confirms.
        """
        try:
            channel = await self.conn_manager.get_channel()
            dlq_name = f"{fila}.dlq"
            await channel.declare_queue(dlq_name, durable=True)
            await channel.declare_queue(
                fila,
                durable=True,
                arguments={
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": dlq_name,
                },
            )

            msg_id = str(mensagem.get("event_id") or uuid.uuid4())
            payload = {
                "id_msg": msg_id,
                "timestamp": datetime.now().isoformat(),
                "data": mensagem,
            }
            await channel.default_exchange.publish(
                aio_pika.Message(
                    body=json.dumps(payload).encode(),
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=fila,
            )
            logger.info(f"[RabbitMQ] Mensagem publicada na fila '{fila}' com sucesso.")
        except Exception as e:
            logger.error(f"[RabbitMQ] Falha ao publicar na fila '{fila}': {e}")
            raise

    async def create_log_msg(self, usuario: str, acao: str, detalhes: dict = None):
        """Cria mensagem de AuditLog para o serviço de logs (ASR01)."""
        return OutboxMessage(
            id=str(uuid.uuid4()),
            queue_name="logs_auditoria_queue",
            payload={
                "usuario": usuario,
                "acao": acao,
                "detalhes": detalhes or {},
            },
        )

    async def create_system_log_msg(
        self,
        service_name: str,
        level: str,
        message: str,
        context: dict = None,
        event_id: str | None = None,
    ):
        """Cria mensagem de SystemLog para o serviço de logs (ASR01)."""
        return OutboxMessage(
            id=str(uuid.uuid4()),
            queue_name="logs_sistema_queue",
            payload={
                "event_id": event_id or str(uuid.uuid4()),
                "service_name": service_name,
                "level": level.upper(),
                "message": message,
                "context": context or {},
            },
        )

    async def create_matriz_msg(self, id_lote: str, id_matriz: str):
        """Cria mensagem de cálculo assíncrono da matriz para o Outbox (ASR06)."""
        return OutboxMessage(
            id=str(uuid.uuid4()),
            queue_name="matriz_calculo_queue",
            payload={
                "id_lote": id_lote,
                "id_matriz": id_matriz,
                "status": "PENDENTE",
            },
        )

    async def publicar_tarefa_matriz(self, id_lote: str, id_matriz: str):
        """Alias mantido por compatibilidade; retorna OutboxMessage para matriz_calculo_queue."""
        return await self.create_matriz_msg(id_lote=id_lote, id_matriz=id_matriz)

    async def create_metadados_msg(self, lote_payload: dict):
        """Cria mensagem de ingestão de lote de metadados para o Outbox."""
        return OutboxMessage(
            id=str(uuid.uuid4()),
            queue_name="metadados_ingestao_queue",
            payload=lote_payload,
        )

    async def publicar_lote_metadados(self, lote_payload: dict):
        """Publica diretamente um lote de metadados na fila de ingestão."""
        fila = "metadados_ingestao_queue"
        await self.ack_publish(fila, lote_payload)
