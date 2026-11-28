import asyncio
import json
import logging

import aio_pika

from .connection import RabbitMQConnection

logger = logging.getLogger(__name__)

PERMANENT_ERRORS = (json.JSONDecodeError, KeyError, ValueError, TypeError)


class RabbitMQConsumer:
    def __init__(self):
        self.conn_manager = RabbitMQConnection()

    async def _enviar_para_dlq(self, message: aio_pika.IncomingMessage, fila: str):
        """Encaminha mensagens descartadas para a fila <fila>.dlq."""
        try:
            channel = await self.conn_manager.get_channel()
            dlq_name = f"{fila}.dlq"
            await channel.declare_queue(dlq_name, durable=True)
            await channel.default_exchange.publish(
                aio_pika.Message(
                    body=message.body,
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=dlq_name,
            )
        except Exception as dlq_err:
            logger.error(f"[RabbitMQ] Falha ao enviar mensagem para DLQ '{fila}.dlq': {dlq_err}")

    async def _processar_mensagem(
        self,
        message: aio_pika.IncomingMessage,
        callback,
        fila: str = "default",
    ):
        """
        Gerencia o ciclo de vida da mensagem (ACK/NACK), enviando erros permanentes
        ou falhas recorrentes para a DLQ sem loop infinito.
        """
        async with message.process(requeue=False, ignore_processed=True):
            try:
                payload = json.loads(message.body.decode())
                logger.info(f"[RabbitMQ] Mensagem recebida: {payload}")

                await callback(payload)

                logger.info("[RabbitMQ] Mensagem processada com sucesso (ACK enviado).")
            except PERMANENT_ERRORS as e:
                logger.error(
                    f"[RabbitMQ] Erro permanente de payload ({type(e).__name__}: {e}). "
                    f"Enviando para '{fila}.dlq' (NACK requeue=False)."
                )
                await self._enviar_para_dlq(message, fila)
                await message.nack(requeue=False)
            except Exception as e:
                should_requeue = not bool(getattr(message, "redelivered", False))
                logger.error(
                    f"[RabbitMQ] Erro ao processar a mensagem: {e}. "
                    f"NACK requeue={should_requeue}."
                )
                if not should_requeue:
                    await self._enviar_para_dlq(message, fila)
                await message.nack(requeue=should_requeue)

    async def _iniciar_consumo(self, callback, fila: str):
        while True:
            try:
                logger.info(f"[RabbitMQ] Tentando conectar e ouvir a fila '{fila}'...")
                channel = await self.conn_manager.get_channel()

                await channel.declare_queue(f"{fila}.dlq", durable=True)
                queue = await channel.declare_queue(fila, durable=True)

                logger.info(f"[RabbitMQ] Ouvindo a fila '{fila}'...")

                await queue.consume(
                    lambda message: self._processar_mensagem(message, callback, fila=fila),
                    no_ack=False,
                )
                await asyncio.Future()

            except asyncio.CancelledError:
                logger.info("[RabbitMQ] Consumidor cancelado pelo sistema.")
                break
            except Exception as e:
                logger.error(f"[RabbitMQ] Conexão perdida com a fila '{fila}': {e}")
                logger.info("[RabbitMQ] Tentando reconectar em 5 segundos...")
                await asyncio.sleep(5)

    async def iniciar_consumo_logs(self, callback):
        """Consome a fila de auditoria (ASR01). Usado pelo Worker de Logs."""
        await self._iniciar_consumo(callback, "logs_auditoria_queue")

    async def iniciar_consumo_system_logs(self, callback):
        """Consome a fila de logs de sistema (ASR01). Usado pelo Worker de Logs."""
        await self._iniciar_consumo(callback, "logs_sistema_queue")

    async def iniciar_consumo_matriz(self, callback):
        """Consome a fila de cálculo de matriz (ASR06). Usado pelo Worker de Matriz."""
        await self._iniciar_consumo(callback, "matriz_calculo_queue")

    async def iniciar_consumo_metadados(self, callback):
        """Consome a fila de ingestão de lotes de metadados."""
        await self._iniciar_consumo(callback, "metadados_ingestao_queue")
