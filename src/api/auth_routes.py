import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth_service import AuthService
from common.outbox.db import get_db
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["Autenticação"])
auth_service = AuthService()
bearer_scheme = HTTPBearer()


class LoginRequest(BaseModel):
    email: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str
    role: str


def _registrar_auditoria_login(
    db: Session,
    email: str,
    role: str,
    status_evento: str,
):
    try:
        event_id = str(uuid4())
        msg = OutboxMessage(
            id=str(uuid4()),
            queue_name="logs_auditoria_queue",
            payload={
                "usuario": email,
                "acao": "LOGIN",
                "detalhes": {
                    "event_id": event_id,
                    "actor_id": email,
                    "actor_role": role,
                    "action": "LOGIN",
                    "resource": "/auth/login",
                    "status": status_evento,
                    "details": {"email": email},
                },
            },
        )
        db.add(msg)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"Não foi possível enfileirar auditoria de login no Outbox: {e}")


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> dict:
    try:
        return auth_service.decode_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token expirado.",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido.",
        )


def require_role(allowed_role: str):
    """Helper já pronto para segregação RBAC (ASR04 / CQ05) nas próximas rotas."""
    def _checker(user: dict = Depends(get_current_user)) -> dict:
        if user.get("role") != allowed_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Acesso negado: perfil {allowed_role} obrigatório.",
            )
        return user
    return _checker


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    result = auth_service.authenticate(payload.email, payload.password)
    if not result:
        _registrar_auditoria_login(
            db=db,
            email=payload.email.strip().lower(),
            role="DESCONHECIDO",
            status_evento="DENIED",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas.",
        )

    _registrar_auditoria_login(
        db=db,
        email=payload.email.strip().lower(),
        role=result["role"],
        status_evento="SUCCESS",
    )
    return result


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return {
        "user_id": current_user["sub"],
        "email": current_user["email"],
        "role": current_user["role"],
    }
