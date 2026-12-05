from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import auth_routes
from api.auth_routes import ANALISTA, DESENVOLVEDOR, require_roles
from api.auth_service import JWT_ALGORITHM, JWT_SECRET_KEY, AuthService
from api.controlador_extracao import router as extracao_router
from api.controlador_log import router as log_router
from api.controlador_matriz import router as matriz_router
from api.controlador_metadados import router as metadados_router
from api.main import app
from common.outbox.db import get_db

AMBOS = {ANALISTA, DESENVOLVEDOR}

MATRIZ_ESPERADA = {
    ("POST", "/metadados/lotes"): {ANALISTA},
    ("POST", "/metadados/lotes/form"): {ANALISTA},
    ("POST", "/metadados/upload"): {ANALISTA},
    ("GET", "/metadados/lotes"): AMBOS,
    ("GET", "/metadados/lotes/{lote_id}"): AMBOS,
    ("POST", "/extracao/banco-sintetico"): {ANALISTA},
    ("POST", "/matriz/lotes/{lote_id}/calcular"): {ANALISTA},
    ("GET", "/matriz/lotes/{lote_id}"): AMBOS,
    ("GET", "/logs/audit"): {DESENVOLVEDOR},
    ("GET", "/logs/system"): {DESENVOLVEDOR},
    ("POST", "/logs/audit"): {DESENVOLVEDOR},
}


class FakeDb:
    def __init__(self):
        self.mensagens = []

    def add(self, msg):
        self.mensagens.append(msg)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _rotas_protegidas():
    rotas = {}
    for router in (metadados_router, extracao_router, matriz_router, log_router):
        for rota in router.routes:
            perfis = set()
            for dep in rota.dependencies:
                perfis |= set(getattr(dep.dependency, "perfis", ()))
            for metodo in rota.methods:
                rotas[(metodo, rota.path)] = perfis
    return rotas


def _token(role):
    return AuthService().create_access_token(user_id="usr_teste", email=f"{role.lower()}@teste.local", role=role)


def _headers(role):
    return {"Authorization": f"Bearer {_token(role)}"}


@pytest.fixture
def db_falso():
    db = FakeDb()
    app.dependency_overrides[get_db] = lambda: db
    yield db
    app.dependency_overrides.clear()


@pytest.fixture
def client(db_falso):
    return TestClient(app, raise_server_exceptions=False)


def _url(caminho):
    return caminho.replace("{lote_id}", str(uuid4()))


def test_matriz_de_acesso_das_rotas_de_dados():
    assert _rotas_protegidas() == MATRIZ_ESPERADA


@pytest.mark.parametrize("metodo,caminho", sorted(MATRIZ_ESPERADA))
def test_sem_token_retorna_401(client, metodo, caminho):
    resp = client.request(metodo, _url(caminho))
    assert resp.status_code == 401


@pytest.mark.parametrize("metodo,caminho", sorted(MATRIZ_ESPERADA))
def test_token_invalido_retorna_401(client, metodo, caminho):
    resp = client.request(metodo, _url(caminho), headers={"Authorization": "Bearer lixo"})
    assert resp.status_code == 401


def test_token_expirado_retorna_401(client):
    agora = datetime.now(timezone.utc)
    expirado = jwt.encode(
        {"sub": "u", "email": "a@b.c", "role": ANALISTA, "iat": agora - timedelta(hours=2), "exp": agora - timedelta(hours=1)},
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    resp = client.get("/metadados/lotes", headers={"Authorization": f"Bearer {expirado}"})
    assert resp.status_code == 401


CASOS_NEGADOS = [
    (metodo, caminho, role)
    for (metodo, caminho), perfis in sorted(MATRIZ_ESPERADA.items())
    for role in sorted(AMBOS - perfis)
]


@pytest.mark.parametrize("metodo,caminho,role", CASOS_NEGADOS)
def test_perfil_sem_permissao_retorna_403_e_audita(client, db_falso, metodo, caminho, role):
    resp = client.request(metodo, _url(caminho), headers=_headers(role))
    assert resp.status_code == 403
    assert len(db_falso.mensagens) == 1
    detalhes = db_falso.mensagens[0].payload["detalhes"]
    assert detalhes["status"] == "DENIED"
    assert detalhes["action"] == "ACESSO"
    assert detalhes["actor_role"] == role
    assert detalhes["resource"].startswith(metodo)


def test_perfil_permitido_passa_pela_checagem():
    for perfis in ({ANALISTA}, {DESENVOLVEDOR}, AMBOS):
        checker = require_roles(*perfis)
        for role in perfis:
            user = {"role": role, "email": "x@y.z"}
            assert checker(SimpleNamespace(method="GET", url=SimpleNamespace(path="/x")), user, FakeDb()) is user


def test_require_roles_nega_perfil_fora_da_lista():
    db = FakeDb()
    checker = require_roles(DESENVOLVEDOR)
    with pytest.raises(HTTPException) as erro:
        checker(SimpleNamespace(method="POST", url=SimpleNamespace(path="/logs/audit")), {"role": ANALISTA, "email": "a@b.c"}, db)
    assert erro.value.status_code == 403
    assert db.mensagens[0].payload["detalhes"]["details"]["perfis_permitidos"] == [DESENVOLVEDOR]


def test_rotas_publicas_continuam_abertas(client):
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
    resp = client.post("/auth/login", json={})
    assert resp.status_code == 422


def test_auth_me_exige_token(client):
    assert client.get("/auth/me").status_code == 401
    resp = client.get("/auth/me", headers=_headers(ANALISTA))
    assert resp.status_code == 200 and resp.json()["role"] == ANALISTA


def test_modulo_exporta_constantes_de_perfil():
    assert auth_routes.ANALISTA == "ANALISTA" and auth_routes.DESENVOLVEDOR == "DESENVOLVEDOR"
