"""
ControladorMetadados – Endpoints de ingestão de lotes de metadados (RF004, RN01).

Aceita lotes via JSON ou formulário, valida obrigatoriamente a base legal
da LGPD (RN01) e dispara registro automático no Serviço de Log (LogSistema).
"""
import os
import json
import logging
from uuid import uuid4

import httpx
from common.outbox.db import get_db
from common.outbox.models.outbox import OutboxMessage
from sqlalchemy.orm import Session

from fastapi import APIRouter, Form, HTTPException, UploadFile, File, Query, Depends
from typing import Optional
from api.schemas import (
    LoteMetadadosIn,
    LoteMetadadosOut,
    LoteMetadadosSummaryOut,
    MetadadosOut,
)

logger = logging.getLogger(__name__)
MATRIZ_SERVICE_URL = os.getenv("MATRIZ_SERVICE_URL", "http://matriz-service:8000")

router = APIRouter(prefix="/metadados", tags=["Metadados"])


# ── POST /metadados/lotes (JSON) ────────────────────────────────────────
@router.post("/lotes", response_model=LoteMetadadosSummaryOut, status_code=201)
def criar_lote_json(payload: LoteMetadadosIn, db: Session = Depends(get_db)):
    """Recebe um lote de metadados via payload JSON."""
    if not payload.base_legal or not payload.base_legal.strip():
        raise HTTPException(status_code=400, detail="Base legal é obrigatória (RN01).")


    try:
        msg_outbox = OutboxMessage(
            id=str(uuid4()),
            queue_name="metadados_ingestao_queue",
            payload=payload.model_dump()
        )
        db.add(msg_outbox)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Erro ao salvar no Outbox: {e}")
        raise HTTPException(status_code=500, detail="Erro interno ao agendar processamento.")

    return {"mensagem": "Lote agendado para processamento.", "status": "PROCESSANDO"}


# ── POST /metadados/lotes/form (Formulário) ─────────────────────────────
@router.post("/lotes/form", response_model=LoteMetadadosSummaryOut, status_code=201)
def criar_lote_formulario(
    nome_lote: str = Form(...),
    base_legal: str = Form(...),
    analista_responsavel: Optional[str] = Form(None),
    metadados_json: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """Recebe um lote de metadados via campos de formulário."""
    metadados_list = []
    if metadados_json:
        try:
            metadados_list = json.loads(metadados_json)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="JSON inválido.")

    payload = LoteMetadadosIn(
        nome_lote=nome_lote, base_legal=base_legal,
        analista_responsavel=analista_responsavel, metadados=metadados_list
    )
    return criar_lote_json(payload, db)


# ── GET /metadados/lotes ────────────────────────────────────────────────
@router.get("/lotes", response_model=list[LoteMetadadosSummaryOut])
async def listar_lotes(limit: int = Query(50, ge=1, le=500)):
    """Repassa a consulta para o serviço dono dos dados."""
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{MATRIZ_SERVICE_URL}/metadados/lotes?limit={limit}")
            return response.json()
        except httpx.RequestError:
            raise HTTPException(status_code=503, detail="Serviço de matriz indisponível.")


# ── GET /metadados/lotes/{lote_id} ──────────────────────────────────────
@router.get("/lotes/{lote_id}", response_model=LoteMetadadosOut)
async def obter_lote(lote_id: str):
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{MATRIZ_SERVICE_URL}/metadados/lotes/{lote_id}")
            if response.status_code == 404:
                raise HTTPException(status_code=404, detail="Lote não encontrado.")
            return response.json()
        except httpx.RequestError:
            raise HTTPException(status_code=503, detail="Serviço de matriz indisponível.")