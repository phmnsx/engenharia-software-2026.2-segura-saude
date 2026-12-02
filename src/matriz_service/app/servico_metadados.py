"""
Serviço de ingestão e consulta de Lotes e Metadados (RF004, RN01).
"""

import json
import logging
from uuid import uuid4

from pydantic import ValidationError

from app.db import get_connection
from app.models import LoteMetadados, Metadados
from common.outbox.db import SessionLocal
from common.outbox.log.logging import send_system_log
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)


def ingerir_lote_metadados(payload: dict) -> dict | None:
    """
    Processa o envelope recebido da fila metadados_ingestao_queue, valida uma
    única vez via LoteMetadados/Metadados, persiste em lote no metadados_db
    e agenda log + cálculo da matriz no Outbox.
    """
    dados = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    event_id = payload.get("id_msg") or dados.get("event_id")
    lote_id = str(dados.get("id_lote") or uuid4())
    metadados_raw = dados.get("metadados") or []

    try:
        lote = LoteMetadados(
            id=lote_id,
            nome_lote=dados.get("nome_lote") or "",
            base_legal=dados.get("base_legal") or "",
            analista_responsavel=dados.get("analista_responsavel"),
            metadados=[
                Metadados(id_lote=lote_id, **m) if isinstance(m, dict) else m
                for m in metadados_raw
            ],
        )
    except ValidationError as exc:
        raise ValueError(f"Payload inválido para LoteMetadados: {exc}") from exc

    with get_connection() as conn, conn.cursor() as cur:
        try:
            if event_id:
                cur.execute(
                    "SELECT id FROM lotes_metadados WHERE event_id = %s OR id = %s;",
                    (str(event_id), lote.id),
                )
                if cur.fetchone():
                    logger.info(f"[Idempotência] Lote {lote.id} (event_id={event_id}) já ingerido.")
                    return None

            cur.execute(
                """
                INSERT INTO lotes_metadados (id, event_id, nome_lote, base_legal, analista_responsavel)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING id;
                """,
                (
                    lote.id,
                    str(event_id) if event_id else None,
                    lote.nome_lote,
                    lote.base_legal,
                    lote.analista_responsavel,
                ),
            )
            inserted = cur.fetchone()
            if not inserted:
                conn.rollback()
                logger.info(f"[Idempotência] Lote {lote.id} já existe.")
                return None

            if lote.metadados:
                cur.executemany(
                    """
                    INSERT INTO metadados
                        (id, id_lote, origem, temporalidade, crm_responsavel, tipo_dado, categoria, base_legal, criptografado, atores_com_acesso)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                    """,
                    [
                        (
                            m.id,
                            lote.id,
                            m.origem,
                            m.temporalidade,
                            m.crm_responsavel,
                            m.tipo_dado,
                            m.categoria,
                            m.base_legal,
                            m.criptografado,
                            json.dumps(m.atores_com_acesso),
                        )
                        for m in lote.metadados
                    ],
                )

            conn.commit()
            logger.info(f"Lote {lote.id} ingerido com sucesso ({len(lote.metadados)} metadado(s)).")
        except Exception as e:
            conn.rollback()
            logger.error(f"Falha ao ingerir lote {lote.id}: {e}")
            raise

    with SessionLocal() as db:
        send_system_log(
            db=db,
            service_name="matriz-service",
            level="INFO",
            message=f"Lote '{lote.nome_lote}' ingerido com {len(lote.metadados)} metadado(s).",
            context={"lote_id": lote.id, "total": len(lote.metadados)},
        )

        if len(lote.metadados) > 0:
            msg_matriz = OutboxMessage(
                id=str(uuid4()),
                queue_name="matriz_calculo_queue",
                payload={
                    "id_lote": lote.id,
                    "id_matriz": str(uuid4()),
                    "status": "PENDENTE",
                },
            )
            db.add(msg_matriz)
            db.commit()

    return {"id": lote.id, "total_metadados": len(lote.metadados)}


def listar_lotes(limit: int = 50) -> list[dict]:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT l.*, COUNT(m.id)::int AS total_metadados
            FROM lotes_metadados l
            LEFT JOIN metadados m ON m.id_lote = l.id
            GROUP BY l.id
            ORDER BY l.data_criacao DESC
            LIMIT %s;
            """,
            (limit,),
        )
        return cur.fetchall()


def obter_lote(lote_id: str) -> LoteMetadados | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM lotes_metadados WHERE id = %s;", (lote_id,))
        lote_row = cur.fetchone()
        if not lote_row:
            return None

        cur.execute("SELECT * FROM metadados WHERE id_lote = %s;", (lote_id,))
        metadados_rows = cur.fetchall()

    return LoteMetadados(
        **lote_row,
        metadados=[Metadados(**m) for m in metadados_rows],
    )
