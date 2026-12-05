import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
COMPOSE = (RAIZ / "compose.yml").read_text(encoding="utf-8")
ENV_EXAMPLE = (RAIZ / ".env.example").read_text(encoding="utf-8")
PADRAO_VARIAVEL = re.compile(r"\$\{([A-Z_]+):-([^}]*)\}")


def _variaveis_do_env_example() -> dict[str, str]:
    pares = {}
    for linha in ENV_EXAMPLE.splitlines():
        if linha.strip() and not linha.lstrip().startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            pares[chave.strip()] = valor.strip()
    return pares


def test_toda_variavel_do_compose_esta_no_env_example():
    usadas = {nome for nome, _ in PADRAO_VARIAVEL.findall(COMPOSE)}
    assert usadas, "o compose deveria usar variaveis de ambiente"
    assert usadas <= set(_variaveis_do_env_example())


def test_valores_do_env_example_sao_os_padroes_do_compose():
    exemplo = _variaveis_do_env_example()
    for nome, padrao in PADRAO_VARIAVEL.findall(COMPOSE):
        assert exemplo[nome] == padrao, nome


def test_gateways_recebem_a_chave_jwt():
    bloco = COMPOSE.split("x-gateway: &gateway", 1)[1].split("services:", 1)[0]
    assert "JWT_SECRET_KEY: ${JWT_SECRET_KEY:-" in bloco


def test_credenciais_do_rabbitmq_vem_de_variaveis_no_broker_e_nos_clientes():
    assert "RABBITMQ_DEFAULT_USER: ${RABBITMQ_USER:-guest}" in COMPOSE
    assert "RABBITMQ_DEFAULT_PASS: ${RABBITMQ_PASS:-guest}" in COMPOSE
    assert "RABBITMQ_USER: ${RABBITMQ_USER:-guest}" in COMPOSE
    assert "RABBITMQ_PASS: ${RABBITMQ_PASS:-guest}" in COMPOSE


def test_senha_do_outbox_nao_esta_fixa_no_compose():
    assert "outbox_pass" not in PADRAO_VARIAVEL.sub("", COMPOSE)


def test_env_real_e_ignorado_pelo_git():
    ignorados = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in [linha.strip() for linha in ignorados]
    assert ".env.example" not in [linha.strip() for linha in ignorados]


def _importar_chave(valor: str | None) -> str:
    ambiente = {k: v for k, v in os.environ.items() if k != "JWT_SECRET_KEY"}
    if valor is not None:
        ambiente["JWT_SECRET_KEY"] = valor
    ambiente["PYTHONPATH"] = os.pathsep.join([str(RAIZ / "src"), str(RAIZ)])
    saida = subprocess.run(
        [sys.executable, "-c", "from api.auth_service import JWT_SECRET_KEY; print(JWT_SECRET_KEY)"],
        env=ambiente, capture_output=True, text=True, check=True,
    )
    return saida.stdout.strip()


def test_servico_de_autenticacao_usa_a_chave_do_ambiente():
    assert _importar_chave("chave-de-teste-123") == "chave-de-teste-123"


def test_chave_do_env_example_e_a_mesma_do_codigo_sem_variavel():
    assert _importar_chave(None) == _variaveis_do_env_example()["JWT_SECRET_KEY"]


def test_nao_ha_arquivo_env_versionado():
    resultado = subprocess.run(
        ["git", "ls-files", ".env"], cwd=RAIZ, capture_output=True, text=True,
    )
    if resultado.returncode != 0:
        pytest.skip("git indisponivel")
    assert resultado.stdout.strip() == ""


# --- Senhas dos usuários internos dos bancos (criados nos init.sql) ---
USUARIOS_INTERNOS = {
    # variável: (arquivo SQL que cria o papel, papel, arquivo com a URL padrão do código)
    "APP_USER_PASSWORD": ("infra/metadados_db/init_user.sql", "app_user", "src/matriz_service/app/db.py"),
    "HOSPITAL_READER_PASSWORD": ("infra/hospital_db/init.sql", "hospital_reader", "src/matriz_service/app/servico_extracao.py"),
    "LOG_WRITER_PASSWORD": ("infra/log_db/init.sql", "log_writer", "src/log_service/app/db.py"),
}


@pytest.mark.parametrize("variavel", USUARIOS_INTERNOS)
def test_init_sql_cria_o_usuario_com_senha_vinda_do_ambiente(variavel):
    arquivo, papel, _ = USUARIOS_INTERNOS[variavel]
    sql = (RAIZ / arquivo).read_text(encoding="utf-8")
    assert "\\getenv" in sql and variavel in sql
    assert re.search(rf"CREATE ROLE {papel} LOGIN PASSWORD :'\w+';", sql)
    assert not re.search(r"PASSWORD\s+'", sql), "senha literal no SQL"


@pytest.mark.parametrize("variavel", USUARIOS_INTERNOS)
def test_compose_entrega_a_mesma_senha_ao_banco_e_ao_cliente(variavel):
    _, papel, _ = USUARIOS_INTERNOS[variavel]
    assert len(re.findall(rf"^\s+{variavel}: \$\{{{variavel}:-", COMPOSE, re.M)) == 1
    assert len(re.findall(rf"{papel}:\$\{{{variavel}:-[^}}]*\}}@", COMPOSE)) == 1


def test_compose_nao_tem_senha_de_usuario_interno_fixa():
    sem_padroes = PADRAO_VARIAVEL.sub("", COMPOSE)
    for senha in ("app_user_dev_pass", "hospital_reader_pass", "log_writer_dev_pass"):
        assert senha not in sem_padroes


@pytest.mark.parametrize("variavel", USUARIOS_INTERNOS)
def test_url_padrao_do_codigo_usa_a_senha_do_env_example(variavel):
    _, papel, codigo = USUARIOS_INTERNOS[variavel]
    fonte = (RAIZ / codigo).read_text(encoding="utf-8")
    achado = re.search(rf"{papel}:([^@\"']+)@", fonte)
    assert achado and achado.group(1) == _variaveis_do_env_example()[variavel]
