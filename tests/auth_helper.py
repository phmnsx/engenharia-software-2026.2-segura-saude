import os

import requests

_BASE = os.getenv("API_URL", "http://localhost:8080")
_CREDENCIAIS = {
    "ANALISTA": ("analista@segurasaude.local", "Analista@123"),
    "DESENVOLVEDOR": ("dev@segurasaude.local", "Dev@123"),
}
_cache: dict[tuple[str, str], dict] = {}


def auth_headers(perfil: str, base_url: str | None = None) -> dict:
    base = base_url or _BASE
    chave = (base, perfil)
    if chave not in _cache:
        email, senha = _CREDENCIAIS[perfil]
        resp = requests.post(
            f"{base}/auth/login",
            json={"email": email, "password": senha},
            timeout=5,
        )
        resp.raise_for_status()
        _cache[chave] = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    return _cache[chave]
