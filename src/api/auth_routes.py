import logging
import os
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.auth_service import AuthService
from common.outbox.db import get_db
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["Autenticação"])
auth_service = AuthService()
bearer_scheme = HTTPBearer()

# Bloqueio de conta após falhas consecutivas de login (RF003 / feat-7b).
MAX_FALHAS_LOGIN = int(os.getenv("LOGIN_MAX_FALHAS", "5"))
BLOQUEIO_LOGIN_MINUTOS = int(os.getenv("LOGIN_BLOQUEIO_MINUTOS", "15"))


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
    motivo: str | None = None,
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
                    "details": {"email": email, **({"motivo": motivo} if motivo else {})},
                },
            },
        )
        db.add(msg)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"Não foi possível enfileirar auditoria de login no Outbox: {e}")


def _segundos_bloqueio_restante(db: Session, email: str) -> int:
    """Segundos até o desbloqueio da conta (0 se não estiver bloqueada). Usa o relógio do banco."""
    restante = db.execute(
        text(
            """
            SELECT CEIL(EXTRACT(EPOCH FROM (locked_until - now())))::int
            FROM login_attempts
            WHERE email = :e AND locked_until > now()
            """
        ),
        {"e": email},
    ).scalar()
    return int(restante or 0)


def _registrar_falha(db: Session, email: str) -> bool:
    """
    Soma 1 falha de forma atômica (o FOR UPDATE serializa tentativas simultâneas
    vindas de gateways diferentes). Retorna True se esta falha bloqueou a conta.
    """
    db.execute(
        text("INSERT INTO login_attempts (email) VALUES (:e) ON CONFLICT DO NOTHING"),
        {"e": email},
    )
    row = db.execute(
        text(
            """
            SELECT failed_count, locked_until, (locked_until > now()) AS ativo
            FROM login_attempts WHERE email = :e FOR UPDATE
            """
        ),
        {"e": email},
    ).one()
    if row.ativo:
        # Tentativa em voo que passou pela checagem antes do bloqueio: não altera a contagem
        # nem prorroga o bloqueio.
        db.commit()
        return False
    # Bloqueio anterior já expirou: a contagem recomeça.
    contagem = 1 if (row.locked_until is not None and not row.ativo) else row.failed_count + 1
    bloquear = contagem >= MAX_FALHAS_LOGIN
    db.execute(
        text(
            """
            UPDATE login_attempts
            SET failed_count = :c,
                updated_at = now(),
                locked_until = CASE WHEN CAST(:b AS boolean)
                                    THEN now() + (:m * interval '1 minute')
                                    ELSE NULL END
            WHERE email = :e
            """
        ),
        {"c": contagem, "b": bloquear, "m": BLOQUEIO_LOGIN_MINUTOS, "e": email},
    )
    db.commit()
    return bloquear


def _zerar_falhas(db: Session, email: str) -> None:
    db.execute(text("DELETE FROM login_attempts WHERE email = :e"), {"e": email})
    db.commit()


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
    email = payload.email.strip().lower()

    # Conta bloqueada: não verifica a senha (nem a correta é aceita) e não revela nada.
    restante = _segundos_bloqueio_restante(db, email)
    if restante:
        _registrar_auditoria_login(
            db=db, email=email, role="DESCONHECIDO",
            status_evento="DENIED", motivo="conta_bloqueada",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Conta temporariamente bloqueada por excesso de tentativas de login.",
            headers={"Retry-After": str(restante)},
        )

    result = auth_service.authenticate(payload.email, payload.password)
    if not result:
        bloqueou = _registrar_falha(db, email)
        _registrar_auditoria_login(
            db=db, email=email, role="DESCONHECIDO", status_evento="DENIED",
            motivo="conta_bloqueada_agora" if bloqueou else "credenciais_invalidas",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas.",
        )

    _zerar_falhas(db, email)
    _registrar_auditoria_login(
        db=db, email=email, role=result["role"], status_evento="SUCCESS",
    )
    return result


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return {
        "user_id": current_user["sub"],
        "email": current_user["email"],
        "role": current_user["role"],
    }
