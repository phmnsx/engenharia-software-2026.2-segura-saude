"""
ControladorMetadados – Endpoints de ingestão de lotes de metadados (RF004, RN01).

Aceita lotes via JSON ou formulário, valida obrigatoriamente a base legal
da LGPD (RN01) e enfileira a ingestão via Outbox/RabbitMQ para o Serviço de Matriz.
"""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Annotated, Optional
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from api.auth_routes import ANALISTA, DESENVOLVEDOR, require_roles
from api.schemas import (
    LoteMetadadosIn,
    LoteMetadadosOut,
    LoteMetadadosSummaryOut,
)
from api.upload_parser import MAX_LINHAS_LOTE, parse_arquivo_metadados
from common.outbox.db import get_db
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)
MATRIZ_SERVICE_URL = os.getenv("MATRIZ_SERVICE_URL", "http://matriz-service:8000")
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

router = APIRouter(prefix="/metadados", tags=["Metadados"])


# ── POST /metadados/lotes (JSON) ────────────────────────────────────────
@router.post("/lotes", response_model=LoteMetadadosSummaryOut, status_code=201, dependencies=[Depends(require_roles(ANALISTA))])
def criar_lote_json(payload: LoteMetadadosIn, db: Session = Depends(get_db)):
    """Recebe um lote de metadados via payload JSON e agenda ingestão via Outbox."""
    if not payload.base_legal or not payload.base_legal.strip():
        raise HTTPException(status_code=400, detail="Base legal é obrigatória (RN01).")
    if len(payload.metadados) > MAX_LINHAS_LOTE:
        raise HTTPException(
            status_code=400,
            detail=f"Lote excede o limite de {MAX_LINHAS_LOTE} linhas (CQ06).",
        )

    lote_id = str(uuid4())
    data_criacao = datetime.now(timezone.utc)
    outbox_payload = payload.model_dump()
    outbox_payload["id_lote"] = lote_id
    outbox_payload["event_id"] = lote_id

    try:
        msg_outbox = OutboxMessage(
            id=str(uuid4()),
            queue_name="metadados_ingestao_queue",
            payload=outbox_payload,
        )
        db.add(msg_outbox)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Erro ao salvar no Outbox: {e}")
        raise HTTPException(status_code=500, detail="Erro interno ao agendar processamento.")

    return {
        "id": lote_id,
        "nome_lote": payload.nome_lote,
        "base_legal": payload.base_legal,
        "analista_responsavel": payload.analista_responsavel,
        "data_criacao": data_criacao.isoformat(),
        "total_metadados": len(payload.metadados),
        "status": "PROCESSANDO",
        "mensagem": "Lote agendado para processamento.",
    }


# ── POST /metadados/lotes/form (Formulário) ─────────────────────────────
@router.post("/lotes/form", response_model=LoteMetadadosSummaryOut, status_code=201, dependencies=[Depends(require_roles(ANALISTA))])
def criar_lote_formulario(
    nome_lote: str = Form(...),
    base_legal: str = Form(...),
    analista_responsavel: Optional[str] = Form(None),
    metadados_json: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Recebe um lote de metadados via campos de formulário."""
    metadados_list = []
    if metadados_json:
        try:
            metadados_list = json.loads(metadados_json)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="JSON inválido.")

    payload = LoteMetadadosIn(
        nome_lote=nome_lote,
        base_legal=base_legal,
        analista_responsavel=analista_responsavel,
        metadados=metadados_list,
    )
    return criar_lote_json(payload, db)


# ── POST /metadados/upload (Arquivo multipart JSON ou CSV) ──────────────
@router.post("/upload", response_model=LoteMetadadosSummaryOut, status_code=201, dependencies=[Depends(require_roles(ANALISTA))])
async def upload_lote_arquivo(
    arquivo: UploadFile = File(...),
    nome_lote: Annotated[Optional[str], Form()] = None,
    base_legal: Annotated[Optional[str], Form()] = None,
    analista_responsavel: Annotated[Optional[str], Form()] = None,
    db: Session = Depends(get_db),
):
    """Recebe arquivo multipart (.json ou .csv), valida RN01 e agenda ingestão via Outbox."""
    conteudo = await arquivo.read(MAX_UPLOAD_BYTES + 1)
    if len(conteudo) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Arquivo acima do limite de 5 MB.")
    dados_arquivo = parse_arquivo_metadados(
        filename=arquivo.filename or "",
        content_type=arquivo.content_type,
        raw_bytes=conteudo,
    )

    base_legal_final = base_legal if base_legal is not None else dados_arquivo.get("base_legal")
    if not base_legal_final or not str(base_legal_final).strip():
        raise HTTPException(status_code=400, detail="Base legal é obrigatória (RN01).")

    nome_padrao = Path(arquivo.filename or "lote_upload").stem or "lote_upload"
    nome_lote_final = (nome_lote or dados_arquivo.get("nome_lote") or nome_padrao).strip() or nome_padrao
    analista_final = (
        analista_responsavel
        if analista_responsavel is not None
        else dados_arquivo.get("analista_responsavel")
    )

    payload = LoteMetadadosIn(
        nome_lote=nome_lote_final,
        base_legal=str(base_legal_final).strip(),
        analista_responsavel=analista_final,
        metadados=dados_arquivo["metadados"],
    )
    return criar_lote_json(payload, db)


# ── GET /metadados/lotes ────────────────────────────────────────────────
@router.get("/lotes", response_model=list[LoteMetadadosSummaryOut], dependencies=[Depends(require_roles(ANALISTA, DESENVOLVEDOR))])
async def listar_lotes(limit: int = Query(50, ge=1, le=500)):
    """Repassa a consulta para o serviço dono dos dados."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(f"{MATRIZ_SERVICE_URL}/metadados/lotes?limit={limit}")
            if response.status_code >= 400:
                raise HTTPException(status_code=502, detail="O Serviço de Matriz recusou a requisição.")
            return response.json()
        except httpx.RequestError:
            raise HTTPException(status_code=503, detail="Serviço de matriz indisponível.")


# ── GET /metadados/lotes/{lote_id} ──────────────────────────────────────
@router.get("/lotes/{lote_id}", response_model=LoteMetadadosOut, dependencies=[Depends(require_roles(ANALISTA, DESENVOLVEDOR))])
async def obter_lote(lote_id: UUID):
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(f"{MATRIZ_SERVICE_URL}/metadados/lotes/{lote_id}")
            if response.status_code == 404:
                raise HTTPException(status_code=404, detail="Lote não encontrado.")
            if response.status_code >= 400:
                raise HTTPException(status_code=502, detail="O Serviço de Matriz recusou a requisição.")
            return response.json()
        except httpx.RequestError:
            raise HTTPException(status_code=503, detail="Serviço de matriz indisponível.")
