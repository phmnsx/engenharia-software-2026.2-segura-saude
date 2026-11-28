import asyncio
import json
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import text
from common.outbox.db import SessionLocal
from app.db import get_connection
from app.servico_matriz import calcular_e_salvar
from common.outbox.log.logging import send_system_log
from common.rabbitmqconfig.consumer import RabbitMQConsumer
from common.rabbitmqconfig.publisher import RabbitMQPublisher

logger = logging.getLogger(__name__)
consumer = RabbitMQConsumer()
publisher = RabbitMQPublisher()

async def _processar_tarefa_matriz(payload: dict):
    id_msg = payload.get("id_msg")
    dados = payload.get("data", {})
    lote_id = dados.get("id_lote")
    matriz_id = dados.get("id_matriz")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM matrizes_risco WHERE event_id = %s;", (id_msg,))
        if cur.fetchone():
            logger.info(f"[Idempotência] Cálculo {id_msg} já realizado. Ignorando.")
            return
        try:
            resultado = calcular_e_salvar(lote_id, matriz_id=matriz_id, event_id=id_msg, cursor=cur)
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise


async def _processar_ingestao_metadados(payload: dict):
    nome_lote = payload.get("nome_lote")
    base_legal = payload.get("base_legal")
    analista = payload.get("analista_responsavel")
    metadados = payload.get("metadados", [])
    lote_id = str(uuid4())

    with SessionLocal() as db:
        try:
            db.execute(
                text("""
                    INSERT INTO lotes_metadados (id, nome_lote, base_legal, analista_responsavel)
                    VALUES (:id, :nome, :base, :analista)
                """),
                {"id": lote_id, "nome": nome_lote, "base": base_legal, "analista": analista}
            )

            # 2. Insere os Metadados
            for m in metadados:
                db.execute(
                    text("""
                        INSERT INTO metadados
                        (id, id_lote, origem, temporalidade, crm_responsavel, tipo_dado, categoria, base_legal, criptografado, atores_com_acesso)
                        VALUES (:id, :id_lote, :origem, :temp, :crm, :tipo, :cat, :base, :cripto, :atores::jsonb)
                    """),
                    {
                        "id": str(uuid4()), "id_lote": lote_id, "origem": m["origem"], 
                        "temp": m["temporalidade"], "crm": m.get("crm_responsavel"),
                        "tipo": m["tipo_dado"], "cat": m["categoria"], "base": m["base_legal"],
                        "cripto": m["criptografado"], "atores": json.dumps(m.get("atores_com_acesso", []))
                    }
                )

            # 3. Salva o Log no Outbox do matriz_service (se ele tiver um)
            # Se não tiver, chame a função enfileirar_log() que fizemos antes
            db.execute(
                text("""
                    INSERT INTO outbox_messages (id, queue_name, payload, status)
                    VALUES (:id, :queue, :payload::jsonb, 'PENDENTE')
                """),
                {
                    "id": str(uuid4()), 
                    "queue": "logs_auditoria_queue",
                    "payload": json.dumps({
                        "usuario": analista or "sistema",
                        "acao": "INGESTAO_METADADOS",
                        "detalhes": {"lote_id": lote_id, "total": len(metadados)}
                    })
                }
            )  
            # 4. COMMIT ATÔMICO (Salva tudo e enfileira o log)
            db.commit()
            logger.info(f"Lote {lote_id} ingerido com sucesso.")

        except Exception as e:
            db.rollback()
            logger.error(f"Falha ao ingerir lote: {e}")
            raise

    # 5. Fora da transação: dispara o cálculo da matriz (se aplicável)
    if len(metadados) > 0:
        try:
            # Aqui o matriz_service chama a própria função de cálculo
            from app.servico_matriz import calcular_e_salvar
            calcular_e_salvar(lote_id)
        except Exception as exc:
            logger.error(f"Falha ao calcular matriz do lote {lote_id}: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task_matriz = asyncio.create_task(
        consumer.iniciar_consumo_matriz(_processar_tarefa_matriz)
    )
    
    task_metadados = asyncio.create_task(
        consumer.iniciar_consumo_metadados(_processar_ingestao_metadados)
    )

    yield
    
    task_matriz.cancel()
    task_metadados.cancel()
    
    try:
        await task_matriz
        await task_metadados
    except asyncio.CancelledError:
        pass
        
    await consumer.conn_manager.close()


app = FastAPI(title="SeguraSaúde - Serviço de Matriz e Metadados", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/matriz/lotes/{lote_id}")
def obter_matriz_risco(lote_id: str):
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
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT l.*, COUNT(m.id) AS total_metadados
            FROM lotes_metadados l
            LEFT JOIN metadados m ON m.id_lote = l.id
            GROUP BY l.id
            ORDER BY l.data_criacao DESC
            LIMIT %s;
            """,
            (limit,),
        )
        return cur.fetchall()


@app.get("/metadados/lotes/{lote_id}")
def obter_lote(lote_id: str):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM lotes_metadados WHERE id = %s;", (lote_id,))
        lote = cur.fetchone()
        if not lote:
            raise HTTPException(status_code=404, detail="Lote não encontrado.")

        cur.execute("SELECT * FROM metadados WHERE id_lote = %s;", (lote_id,))
        lote["metadados"] = cur.fetchall()
        return lote