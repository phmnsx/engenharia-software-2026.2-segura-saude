import asyncio
import logging
import socket
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from api.auth_routes import router as auth_router
from api.controlador_extracao import router as extracao_router
from api.controlador_log import router as log_router
from api.controlador_matriz import router as matriz_router
from api.controlador_metadados import router as metadados_router
from common.outbox.workers.outbox_worker import processar_outbox
from common.rabbitmqconfig.connection import RabbitMQConnection

logger = logging.getLogger(__name__)
conn = RabbitMQConnection()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await conn.connect()
    except Exception as e:
        logger.warning(f"RabbitMQ indisponível no startup; API seguirá operando via Outbox: {e}")

    app.state.rabbit_conn = conn
    task_outbox = asyncio.create_task(processar_outbox())
    yield

    task_outbox.cancel()
    try:
        await task_outbox
    except asyncio.CancelledError:
        pass
    await conn.close()


app = FastAPI(title="SeguraSaúde - API Gateway", lifespan=lifespan)

app.include_router(metadados_router)
app.include_router(extracao_router)
app.include_router(matriz_router)
app.include_router(auth_router)
app.include_router(log_router)


@app.get("/")
async def read_root():
    return {"container_id": socket.gethostname()}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/status")
async def status(request: Request):
    rabbit_conn = request.app.state.rabbit_conn
    try:
        channel = await rabbit_conn.get_channel()
        connected = bool(channel and not channel.is_closed)
    except Exception:
        connected = False
    return {"status": "ok", "connection": connected}
