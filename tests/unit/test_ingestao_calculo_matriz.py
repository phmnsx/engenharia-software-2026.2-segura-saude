from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi import HTTPException

from api.auth_routes import LoginRequest, login
from fastapi import HTTPException
from api.controlador_log import registrar_audit_log
from api.controlador_matriz import calcular_matriz_risco
from api.controlador_metadados import criar_lote_json
from api.schemas import AuditLogManualIn, LoteMetadadosIn


def test_criar_lote_json_salva_no_outbox():
    payload = LoteMetadadosIn(
        nome_lote="Lote Teste",
        base_legal="Consentimento",
        analista_responsavel="teste",
        metadados=[],
    )
    mock_db = MagicMock()

    resultado = criar_lote_json(payload, db=mock_db)

    assert resultado["status"] == "PROCESSANDO"
    assert resultado["id"]
    assert resultado["total_metadados"] == 0
    assert mock_db.add.called
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.queue_name == "metadados_ingestao_queue"
    assert outbox_msg.payload["id_lote"] == resultado["id"]
    assert mock_db.commit.called


@pytest.mark.asyncio
async def test_calcular_matriz_risco_salva_no_outbox():
    mock_db = MagicMock()

    with patch(
        "api.controlador_matriz._lote_confirmado_sem_metadados",
        new=AsyncMock(return_value=False),
    ):
        resultado = await calcular_matriz_risco("lote-abc-123", db=mock_db)

    assert resultado["status"] == "PENDENTE"
    assert resultado["id_lote"] == "lote-abc-123"
    assert mock_db.add.called
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.queue_name == "matriz_calculo_queue"
    assert outbox_msg.payload["id_lote"] == "lote-abc-123"
    assert outbox_msg.payload["id_matriz"] == resultado["id_matriz"]
    assert mock_db.commit.called


@pytest.mark.asyncio
async def test_calcular_matriz_risco_lote_sem_metadados_retorna_422_sem_enfileirar():
    mock_db = MagicMock()

    with patch(
        "api.controlador_matriz._lote_confirmado_sem_metadados",
        new=AsyncMock(return_value=True),
    ):
        with pytest.raises(HTTPException) as exc:
            await calcular_matriz_risco("lote-vazio", db=mock_db)

    assert exc.value.status_code == 422
    assert not mock_db.add.called


@pytest.mark.asyncio
async def test_registrar_audit_log_salva_no_outbox():
    mock_db = MagicMock()
    payload = AuditLogManualIn(
        actor_id="dev_01",
        actor_role="DESENVOLVEDOR",
        action="REVISAO",
        resource="lote_1",
        motivo="Verificação LGPD",
    )

    resultado = await registrar_audit_log(payload, db=mock_db)

    assert resultado["actor_id"] == "dev_01"
    assert resultado["actor_role"] == "DESENVOLVEDOR"
    assert mock_db.add.called
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.queue_name == "logs_auditoria_queue"
    assert outbox_msg.payload["detalhes"]["event_id"] == resultado["event_id"]
    assert mock_db.commit.called


def test_login_registra_auditoria_no_outbox():
    mock_db = MagicMock()
    req = LoginRequest(email="analista@segurasaude.local", password="Analista@123")

    with patch("api.auth_routes._segundos_bloqueio_restante", return_value=0), \
         patch("api.auth_routes._zerar_falhas") as zerar:
        resultado = login(req, db=mock_db)

    assert resultado["role"] == "ANALISTA"
    zerar.assert_called_once()
    assert mock_db.add.called
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.queue_name == "logs_auditoria_queue"
    assert outbox_msg.payload["detalhes"]["status"] == "SUCCESS"
    assert mock_db.commit.called


# ── feat-7b: bloqueio de conta após 5 falhas consecutivas (RF003) ────────
def test_login_senha_errada_registra_falha_e_retorna_401():
    mock_db = MagicMock()
    req = LoginRequest(email="analista@segurasaude.local", password="errada")

    with patch("api.auth_routes._segundos_bloqueio_restante", return_value=0), \
         patch("api.auth_routes._registrar_falha", return_value=False) as falha:
        with pytest.raises(HTTPException) as exc:
            login(req, db=mock_db)

    assert exc.value.status_code == 401
    falha.assert_called_once()
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.payload["detalhes"]["status"] == "DENIED"
    assert outbox_msg.payload["detalhes"]["details"]["motivo"] == "credenciais_invalidas"


def test_login_quinta_falha_audita_bloqueio():
    mock_db = MagicMock()
    req = LoginRequest(email="analista@segurasaude.local", password="errada")

    with patch("api.auth_routes._segundos_bloqueio_restante", return_value=0), \
         patch("api.auth_routes._registrar_falha", return_value=True):
        with pytest.raises(HTTPException) as exc:
            login(req, db=mock_db)

    assert exc.value.status_code == 401
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.payload["detalhes"]["details"]["motivo"] == "conta_bloqueada_agora"


def test_login_conta_bloqueada_retorna_429_mesmo_com_senha_correta():
    mock_db = MagicMock()
    req = LoginRequest(email="analista@segurasaude.local", password="Analista@123")

    with patch("api.auth_routes._segundos_bloqueio_restante", return_value=600), \
         patch("api.auth_routes._registrar_falha") as falha, \
         patch("api.auth_routes._zerar_falhas") as zerar:
        with pytest.raises(HTTPException) as exc:
            login(req, db=mock_db)

    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "600"
    falha.assert_not_called()
    zerar.assert_not_called()
    outbox_msg = mock_db.add.call_args[0][0]
    assert outbox_msg.payload["detalhes"]["details"]["motivo"] == "conta_bloqueada"
