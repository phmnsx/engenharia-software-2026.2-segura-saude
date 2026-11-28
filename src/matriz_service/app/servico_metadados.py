"""
Serviço de ingestão e consulta de Lotes e Metadados (RF004, RN01).
"""

import json
import logging
from uuid import uuid4

from app.db import get_connection
from common.outbox.db import SessionLocal
from common.outbox.log.logging import send_system_log
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)


def ingerir_lote_metadados(payload: dict) -> dict | None:
    """
    Processa o envelope recebido da fila metadados_ingestao_queue, persiste
    o lote e seus metadados no metadados_db e agenda log + cálculo da matriz no Outbox.
    """
    dados = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    event_id = payload.get("id_msg") or dados.get("event_id")
    lote_id = dados.get("id_lote") or str(uuid4())
    nome_lote = dados.get("nome_lote")
    base_legal = dados.get("base_legal")
    analista = dados.get("analista_responsavel")
    metadados = dados.get("metadados") or []

    if not nome_lote or not str(nome_lote).strip():
        raise ValueError("Payload inválido: 'nome_lote' é obrigatório.")
    if not base_legal or not str(base_legal).strip():
        raise ValueError("Payload inválido: 'base_legal' é obrigatória (RN01).")

    with get_connection() as conn, conn.cursor() as cur:
        try:
            if event_id:
                cur.execute(
                    "SELECT id FROM lotes_metadados WHERE event_id = %s OR id = %s;",
                    (str(event_id), str(lote_id)),
                )
                if cur.fetchone():
                    logger.info(f"[Idempotência] Lote {lote_id} (event_id={event_id}) já ingerido.")
                    return None

            cur.execute(
                """
                INSERT INTO lotes_metadados (id, event_id, nome_lote, base_legal, analista_responsavel)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING id;
                """,
                (str(lote_id), str(event_id) if event_id else None, nome_lote, base_legal, analista),
            )
            inserted = cur.fetchone()
            if not inserted:
                conn.rollback()
                logger.info(f"[Idempotência] Lote {lote_id} já existe.")
                return None

            for m in metadados:
                cur.execute(
                    """
                    INSERT INTO metadados
                        (id, id_lote, origem, temporalidade, crm_responsavel, tipo_dado, categoria, base_legal, criptografado, atores_com_acesso)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                    """,
                    (
                        str(uuid4()),
                        str(lote_id),
                        m["origem"],
                        m["temporalidade"],
                        m["crm_responsavel"],
                        m.get("tipo_dado"),
                        m.get("categoria"),
                        m.get("base_legal"),
                        bool(m.get("criptografado", False)),
                        json.dumps(m.get("atores_com_acesso", [])),
                    ),
                )

            conn.commit()
            logger.info(f"Lote {lote_id} ingerido com sucesso ({len(metadados)} metadado(s)).")
        except Exception as e:
            conn.rollback()
            logger.error(f"Falha ao ingerir lote {lote_id}: {e}")
            raise

    with SessionLocal() as db:
        send_system_log(
            db=db,
            service_name="matriz-service",
            level="INFO",
            message=f"Lote '{nome_lote}' ingerido com {len(metadados)} metadado(s).",
            context={"lote_id": str(lote_id), "total": len(metadados)},
        )

        if len(metadados) > 0:
            msg_matriz = OutboxMessage(
                id=str(uuid4()),
                queue_name="matriz_calculo_queue",
                payload={
                    "id_lote": str(lote_id),
                    "id_matriz": str(uuid4()),
                    "status": "PENDENTE",
                },
            )
            db.add(msg_matriz)
            db.commit()

    return {"id": str(lote_id), "total_metadados": len(metadados)}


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


def obter_lote(lote_id: str) -> dict | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM lotes_metadados WHERE id = %s;", (lote_id,))
        lote = cur.fetchone()
        if not lote:
            return None

        cur.execute("SELECT * FROM metadados WHERE id_lote = %s;", (lote_id,))
        lote["metadados"] = cur.fetchall()
        return lote
