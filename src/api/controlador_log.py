"""
ControladorLog – consulta de logs e registro manual de AuditLog (RF005).

Expõe no gateway a leitura dos logs do sistema e dos audit logs e o
registro de um AuditLog com motivo obrigatório. O gateway encaminha
consultas GET via HTTP e registros POST via Outbox/RabbitMQ ao Serviço de Log;
não há rota de alteração nem de exclusão, porque os logs são append-only
(RNF001, ASR01).
"""

import json
import logging
import os
import urllib.error
import urllib.request
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from api.auth_routes import DESENVOLVEDOR, require_roles
from api.schemas import AuditLogManualIn
from common.outbox.db import get_db
from common.rabbitmqconfig.publisher import RabbitMQPublisher

logger = logging.getLogger(__name__)
LOG_SERVICE_URL = os.getenv("LOG_SERVICE_URL", "http://log-service:8000")
TIMEOUT_SEGUNDOS = 3.0

router = APIRouter(prefix="/logs", tags=["Logs"])
publisher = RabbitMQPublisher()


def _chamar_servico_log(metodo: str, caminho: str, corpo: dict | None = None):
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    req = urllib.request.Request(
        f"{LOG_SERVICE_URL}{caminho}",
        data=dados,
        headers={"Content-Type": "application/json"},
        method=metodo,
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEGUNDOS) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 409:
            raise HTTPException(status_code=409, detail="Evento já registrado.")
        raise HTTPException(
            status_code=502,
            detail="O Serviço de Log recusou a requisição.",
        )
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(
            status_code=503,
            detail="Serviço de Log indisponível. O registro não foi gravado; tente novamente.",
        )


# ── GET /logs/audit (somente leitura via HTTP) ─────────────────────────
@router.get("/audit", dependencies=[Depends(require_roles(DESENVOLVEDOR))])
def listar_audit_logs(limit: int = Query(50, ge=1, le=500)):
    """Lista os audit logs mais recentes."""
    return _chamar_servico_log("GET", f"/logs/audit?limit={limit}")


# ── GET /logs/system (somente leitura via HTTP) ────────────────────────
@router.get("/system", dependencies=[Depends(require_roles(DESENVOLVEDOR))])
def listar_logs_sistema(limit: int = Query(50, ge=1, le=500)):
    """Lista os logs do sistema mais recentes."""
    return _chamar_servico_log("GET", f"/logs/system?limit={limit}")


# ── POST /logs/audit (registro manual via Outbox/RabbitMQ) ────────────
@router.post("/audit", status_code=201, dependencies=[Depends(require_roles(DESENVOLVEDOR))])
async def registrar_audit_log(payload: AuditLogManualIn, db: Session = Depends(get_db)):
    """Registra um AuditLog manual gravando no Outbox para publicação na fila do RabbitMQ (RF005)."""
    corpo = {
        "event_id": str(uuid4()),
        "actor_id": payload.actor_id,
        "actor_role": payload.actor_role,
        "action": payload.action,
        "resource": payload.resource,
        "status": "SUCCESS",
        "details": {"motivo": payload.motivo, "origem": "registro_manual"},
    }

    try:
        outbox_msg = await publisher.create_log_msg(
            usuario=payload.actor_id,
            acao=payload.action,
            detalhes=corpo,
        )
        db.add(outbox_msg)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Erro ao salvar AuditLog no Outbox: {e}")
        raise HTTPException(
            status_code=503,
            detail="Mensageria indisponível. O registro não foi gravado; tente novamente.",
        )

    return corpo
