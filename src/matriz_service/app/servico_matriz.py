"""
Serviço de cálculo e persistência da Matriz de Risco (RF001, DT03).
Pode ser acionado tanto de forma assíncrona via RabbitMQ quanto diretamente.
"""

from datetime import datetime
import json
from typing import Optional
from uuid import uuid4

from app.db import get_connection
from app.models import MatrizDeRisco, NivelRisco
from app.motor_risco import calcular_matriz_lote
from common.outbox.db import SessionLocal
from common.outbox.log.logging import send_system_log


def _executar_calculo_com_cursor(
    cur,
    lote_id: str,
    matriz_id: Optional[str] = None,
    event_id: Optional[str] = None,
) -> tuple[Optional[dict], Optional[dict], int]:
    cur.execute("SELECT * FROM lotes_metadados WHERE id = %s;", (lote_id,))
    lote = cur.fetchone()
    if not lote:
        return None, None, 0

    cur.execute("SELECT * FROM metadados WHERE id_lote = %s;", (lote_id,))
    metadados_rows = cur.fetchall()

    metadados_processados = []
    for m in metadados_rows:
        m_dict = dict(m)
        if isinstance(m_dict.get("atores_com_acesso"), str):
            try:
                m_dict["atores_com_acesso"] = json.loads(m_dict["atores_com_acesso"])
            except json.JSONDecodeError:
                m_dict["atores_com_acesso"] = []
        metadados_processados.append(m_dict)

    nivel_risco, recomendacao, detalhes = calcular_matriz_lote(metadados_processados)
    matriz = MatrizDeRisco(
        id=matriz_id or str(uuid4()),
        id_lote=lote_id,
        nivel_risco=NivelRisco(nivel_risco),
        recomendacao_acao=recomendacao,
        detalhes=detalhes,
    )

    cur.execute(
        """
        INSERT INTO matrizes_risco (id, event_id, id_lote, nivel_risco, recomendacao_acao, detalhes)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb)
        RETURNING id, id_lote, nivel_risco, recomendacao_acao, detalhes, data_hora;
        """,
        (
            matriz.id,
            str(event_id) if event_id else None,
            matriz.id_lote,
            int(matriz.nivel_risco),
            matriz.recomendacao_acao,
            json.dumps(matriz.detalhes or []),
        ),
    )
    matriz_row = cur.fetchone()
    data_hora = matriz_row["data_hora"]
    if isinstance(data_hora, str):
        data_hora = datetime.fromisoformat(data_hora)

    matriz_final = matriz.model_copy(
        update={
            "id": str(matriz_row["id"]),
            "data_hora": data_hora,
        }
    )
    return lote, matriz_final, len(metadados_processados)


def calcular_e_salvar(
    lote_id: str,
    matriz_id: Optional[str] = None,
    event_id: Optional[str] = None,
    cursor=None,
) -> Optional[dict]:
    """
    Executa o cálculo da Matriz de Risco para um lote de metadados (RF001, DT03),
    persiste o resultado na base de dados e emite log de sistema via Outbox.

    Retorna o dicionário da matriz calculada ou None se o lote não existir.
    """
    if cursor is not None:
        lote, matriz_persistida, total_metadados = _executar_calculo_com_cursor(
            cursor, lote_id, matriz_id=matriz_id, event_id=event_id
        )
        if not lote:
            return None
    else:
        with get_connection() as conn, conn.cursor() as cur:
            lote, matriz_persistida, total_metadados = _executar_calculo_com_cursor(
                cur, lote_id, matriz_id=matriz_id, event_id=event_id
            )
            if not lote:
                return None
            conn.commit()

    with SessionLocal() as db:
        send_system_log(
            db=db,
            service_name="matriz-service",
            level="INFO",
            message=f"Matriz de risco calculada para o lote '{lote['nome_lote']}' (Nível: {int(matriz_persistida.nivel_risco)}).",
            context={
                "lote_id": str(lote_id),
                "matriz_id": matriz_persistida.id,
                "nivel_risco": int(matriz_persistida.nivel_risco),
                "recomendacao_acao": matriz_persistida.recomendacao_acao,
                "total_metadados": total_metadados,
            },
        )

    return matriz_persistida.model_dump()
