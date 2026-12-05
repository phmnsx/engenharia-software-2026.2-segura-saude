"""
ControladorExtracao – Extração de metadados do banco PostgreSQL sintético
do hospital (RF006, ASR03, D01, CQ03).
"""

import logging
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from api.auth_routes import ANALISTA, require_roles
from api.schemas import ExtracaoBancoIn, LoteMetadadosOut
from common.outbox.db import get_db
from common.outbox.log.logging import send_system_log

logger = logging.getLogger(__name__)
MATRIZ_SERVICE_URL = os.getenv("MATRIZ_SERVICE_URL", "http://matriz-service:8000")

router = APIRouter(prefix="/extracao", tags=["Extração"])


class ControladorExtracao:
    """Encapsula o acionamento da extração do banco sintético no serviço de metadados."""

    def __init__(self, service_url: str = MATRIZ_SERVICE_URL):
        self.service_url = service_url

    async def extrair_banco_sintetico(
        self,
        payload: ExtracaoBancoIn,
        db: Session,
    ) -> dict:
        if not payload.base_legal or not payload.base_legal.strip():
            raise HTTPException(status_code=400, detail="Base legal é obrigatória (RN01).")

        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(
                    f"{self.service_url}/extracao/executar",
                    json=payload.model_dump(),
                )
            except httpx.RequestError as exc:
                self._registrar_falha_gateway(db, f"Serviço de matriz/extração indisponível: {exc}")
                raise HTTPException(
                    status_code=503,
                    detail={
                        "codigo": "CQ03_SERVICO_INDISPONIVEL",
                        "mensagem": "Serviço de extração indisponível no momento.",
                        "detalhe": str(exc),
                        "lotes_parciais": 0,
                    },
                )

        if response.status_code >= 400:
            try:
                body = response.json()
                detalhe = body.get("detail", body)
            except Exception:
                detalhe = response.text or "Erro na extração do banco sintético."
            raise HTTPException(status_code=response.status_code, detail=detalhe)

        return response.json()

    @staticmethod
    def _registrar_falha_gateway(db: Session, mensagem: str) -> None:
        try:
            send_system_log(
                db=db,
                service_name="api-gateway",
                level="ERROR",
                message=mensagem,
                context={"rota": "/extracao/banco-sintetico", "lotes_parciais": 0},
            )
        except Exception as exc:
            logger.warning(f"Não foi possível registrar erro no Outbox do gateway: {exc}")


controlador_extracao = ControladorExtracao()


@router.post("/banco-sintetico", response_model=LoteMetadadosOut, status_code=201, dependencies=[Depends(require_roles(ANALISTA))])
async def extrair_metadados_banco_sintetico(
    payload: ExtracaoBancoIn,
    db: Session = Depends(get_db),
):
    """
    Conecta-se exclusivamente ao banco PostgreSQL sintético hospitalar (D01, ASR03),
    mapeia o dicionário de dados e persiste atomicamente o LoteMetadados.
    """
    return await controlador_extracao.extrair_banco_sintetico(payload, db)
