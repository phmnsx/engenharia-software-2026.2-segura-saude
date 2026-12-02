"""
ControladorMatriz – Endpoints para cálculo e consulta da Matriz de Risco (RF001, DT03).

O gateway encaminha solicitações de cálculo (POST) via Outbox/RabbitMQ para o
Serviço de Matriz e consultas (GET) via HTTP.
"""

import json
import logging
import os
import urllib.error
import urllib.request
from uuid import UUID, uuid4

import httpx

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from api.auth_routes import ANALISTA, DESENVOLVEDOR, require_roles
from api.schemas import MatrizDeRiscoOut
from common.outbox.db import get_db
from common.rabbitmqconfig.publisher import RabbitMQPublisher

logger = logging.getLogger(__name__)
MATRIZ_SERVICE_URL = os.getenv("MATRIZ_SERVICE_URL", "http://matriz-service:8000")
TIMEOUT_SEGUNDOS = 5.0

router = APIRouter(prefix="/matriz", tags=["Matriz de Risco"])
publisher = RabbitMQPublisher()


def _chamar_servico_matriz(metodo: str, caminho: str):
    req = urllib.request.Request(
        f"{MATRIZ_SERVICE_URL}{caminho}",
        headers={"Content-Type": "application/json"},
        method=metodo,
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEGUNDOS) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            detalhe = "Recurso não encontrado."
            try:
                detalhe = json.loads(e.read().decode("utf-8")).get("detail", detalhe)
            except Exception:
                pass
            raise HTTPException(status_code=404, detail=detalhe)
        raise HTTPException(
            status_code=502,
            detail="O Serviço de Matriz recusou a requisição.",
        )
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(
            status_code=503,
            detail="Serviço de Matriz indisponível no momento.",
        )


async def _lote_confirmado_sem_metadados(lote_id: UUID) -> bool:
    """
    Consulta o Serviço de Matriz por HTTP antes de enfileirar o cálculo.
    Só retorna True quando o lote existe e não tem metadados. Lote ainda não
    ingerido (consistência eventual) ou serviço indisponível não bloqueiam o
    enfileiramento, para preservar a resiliência do Outbox.
    """
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SEGUNDOS) as client:
            resp = await client.get(f"{MATRIZ_SERVICE_URL}/metadados/lotes/{lote_id}")
    except httpx.RequestError:
        return False
    if resp.status_code != 200:
        return False
    return not resp.json().get("metadados")


# ── POST /matriz/lotes/{lote_id}/calcular (assíncrono via Outbox/RabbitMQ) ─
@router.post("/lotes/{lote_id}/calcular", status_code=202, dependencies=[Depends(require_roles(ANALISTA))])
async def calcular_matriz_risco(lote_id: UUID, db: Session = Depends(get_db)):
    """
    Solicita o cálculo assíncrono da Matriz de Risco gravando a tarefa no Outbox
    para publicação na fila do RabbitMQ (ASR06).
    """
    if await _lote_confirmado_sem_metadados(lote_id):
        raise HTTPException(
            status_code=422,
            detail="Lote sem metadados: não há o que calcular.",
        )

    lote_id = str(lote_id)
    id_matriz = str(uuid4())
    try:
        outbox_msg = await publisher.create_matriz_msg(
            id_lote=lote_id,
            id_matriz=id_matriz,
        )
        db.add(outbox_msg)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Erro ao enfileirar cálculo da matriz para lote {lote_id}: {e}")
        raise HTTPException(
            status_code=503,
            detail="Mensageria indisponível. O cálculo não foi enfileirado; tente novamente.",
        )
    return {
        "id_matriz": id_matriz,
        "id_lote": lote_id,
        "status": "PENDENTE",
        "mensagem": "Cálculo da matriz de risco enfileirado.",
    }


# ── GET /matriz/lotes/{lote_id} (somente leitura via HTTP) ─────────────
@router.get("/lotes/{lote_id}", response_model=MatrizDeRiscoOut, dependencies=[Depends(require_roles(ANALISTA, DESENVOLVEDOR))])
def obter_matriz_risco(lote_id: UUID):
    """
    Retorna a Matriz de Risco mais recente calculada para o lote informado.
    """
    return _chamar_servico_matriz("GET", f"/matriz/lotes/{lote_id}")
