import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import Optional
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from app.db import get_connection
from app.servico_extracao import ExtracaoErro, executar_extracao_banco_sintetico
from app.servico_matriz import calcular_e_salvar
from app.servico_metadados import (
    ingerir_lote_metadados,
    listar_lotes as listar_lotes_service,
    obter_lote as obter_lote_service,
)
from common.outbox.workers.outbox_worker import processar_outbox
from common.rabbitmqconfig.consumer import RabbitMQConsumer

logger = logging.getLogger(__name__)
consumer = RabbitMQConsumer()


async def _processar_tarefa_matriz(payload: dict):
    id_msg = payload.get("id_msg")
    dados = payload.get("data", {})
    lote_id = dados.get("id_lote")
    matriz_id = dados.get("id_matriz")

    if not lote_id:
        raise ValueError("Mensagem de cálculo de matriz sem 'id_lote'.")

    with get_connection() as conn, conn.cursor() as cur:
        if id_msg:
            cur.execute("SELECT id FROM matrizes_risco WHERE event_id = %s;", (str(id_msg),))
            if cur.fetchone():
                logger.info(f"[Idempotência] Cálculo {id_msg} já realizado. Ignorando.")
                return
        cur.execute("SELECT 1 FROM metadados WHERE id_lote = %s LIMIT 1;", (lote_id,))
        if not cur.fetchone():
            # Lote inexistente ou sem metadados: não grava matriz vazia (fix-1).
            # Finaliza a mensagem (ACK) em vez de reenfileirar.
            logger.warning(f"Lote {lote_id} inexistente ou sem metadados ao calcular matriz; mensagem finalizada.")
            return
        try:
            resultado = calcular_e_salvar(
                lote_id, matriz_id=matriz_id, event_id=id_msg, cursor=cur
            )
            conn.commit()
            if resultado is None:
                logger.warning(f"Lote {lote_id} não encontrado ao calcular matriz; mensagem finalizada.")
        except Exception:
            conn.rollback()
            raise


async def _processar_ingestao_metadados(payload: dict):
    ingerir_lote_metadados(payload)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task_matriz = asyncio.create_task(
        consumer.iniciar_consumo_matriz(_processar_tarefa_matriz)
    )
    task_metadados = asyncio.create_task(
        consumer.iniciar_consumo_metadados(_processar_ingestao_metadados)
    )
    task_outbox = asyncio.create_task(processar_outbox())

    yield

    for task in (task_matriz, task_metadados, task_outbox):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    await consumer.conn_manager.close()


app = FastAPI(title="SeguraSaúde - Serviço de Matriz e Metadados", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/matriz/lotes/{lote_id}")
def obter_matriz_risco(lote_id: UUID):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM lotes_metadados WHERE id = %s;", (lote_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Lote não encontrado.")

        cur.execute(
            """
            SELECT id, id_lote, nivel_risco, recomendacao_acao, detalhes, data_hora
            FROM matrizes_risco
            WHERE id_lote = %s
            ORDER BY data_hora DESC
            LIMIT 1;
            """,
            (lote_id,),
        )
        matriz = cur.fetchone()
        if not matriz:
            raise HTTPException(
                status_code=404,
                detail="Matriz de risco ainda não calculada para este lote.",
            )

        if isinstance(matriz.get("detalhes"), str):
            matriz["detalhes"] = json.loads(matriz["detalhes"])
        return matriz


@app.get("/metadados/lotes")
def listar_lotes(limit: int = Query(50, ge=1, le=500)):
    return listar_lotes_service(limit=limit)


@app.get("/metadados/lotes/{lote_id}")
def obter_lote(lote_id: UUID):
    lote = obter_lote_service(lote_id=lote_id)
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    return lote


class ExtracaoExecucaoIn(BaseModel):
    base_legal: str
    nome_lote: Optional[str] = None
    analista_responsavel: Optional[str] = None
    schema_name: str = "public"
    db_url: Optional[str] = None


@app.post("/extracao/executar", status_code=201)
def executar_extracao(payload: ExtracaoExecucaoIn):
    if not payload.base_legal or not payload.base_legal.strip():
        raise HTTPException(status_code=400, detail="Base legal é obrigatória (RN01).")
    try:
        return executar_extracao_banco_sintetico(
            base_legal=payload.base_legal,
            nome_lote=payload.nome_lote,
            analista_responsavel=payload.analista_responsavel,
            schema_name=payload.schema_name,
            db_url=payload.db_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ExtracaoErro as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
