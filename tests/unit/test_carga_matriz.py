"""
Teste de carga – Motor de Cálculo da Matriz de Risco (CQ06).

Cenário CQ06 (P3): o cálculo da Matriz de Risco para um lote de 10.000
metadados deve terminar em no máximo 5 segundos.

O gerador é determinístico (seed fixa), então todo run do CI calcula
exatamente o mesmo lote — o teste não fica intermitente.

Execução isolada:   pytest -m carga
Pular localmente:   pytest -m "not carga"
"""

import random
import time

import pytest

from app.models import NivelRisco
from app.motor_risco import calcular_matriz_lote

QTD_METADADOS = 10_000
LIMITE_SEGUNDOS = 5.0
SEED = 20261130

# Origens cobrindo os três pesos de sensibilidade do motor:
# saúde (peso 3), PII (peso 2) e dado técnico (peso 1).
ORIGENS_SAUDE = ["tb_prontuario", "tb_exames", "cid_internacao", "laudo_imagem", "receita_medica"]
ORIGENS_PII = ["tb_paciente_cpf", "contato_email", "telefone_paciente", "cartao_sus", "endereco_paciente"]
ORIGENS_TECNICAS = ["log_sistema", "id_interno", "timestamp_evento", "versao_app", "status_fila"]

# Mistura de atores clínicos e não clínicos para exercitar a regra de exposição.
ATORES = ["medico", "enfermeiro", "recepcao", "ti", "financeiro", "terceiro", "estagiario", "marketing"]


def gerar_metadados_sinteticos(qtd: int, seed: int = SEED) -> list:
    """Gera `qtd` metadados sintéticos de saúde de forma determinística."""
    rng = random.Random(seed)
    grupos = [ORIGENS_SAUDE, ORIGENS_PII, ORIGENS_TECNICAS]
    metadados = []
    for i in range(qtd):
        origem = rng.choice(rng.choice(grupos))
        metadados.append(
            {
                "id": f"meta-{i:05d}",
                "origem": origem,
                "tipo_dado": "texto",
                "categoria": "sintetico",
                "criptografado": rng.random() < 0.5,
                "atores_com_acesso": rng.sample(ATORES, rng.randint(0, 4)),
            }
        )
    return metadados


@pytest.fixture(scope="module")
def lote_10k():
    return gerar_metadados_sinteticos(QTD_METADADOS)


def test_gerador_e_deterministico():
    """Mesma seed gera exatamente o mesmo lote (reprodutibilidade no CI)."""
    assert gerar_metadados_sinteticos(100) == gerar_metadados_sinteticos(100)


@pytest.mark.carga
def test_cq06_matriz_10k_metadados_abaixo_de_5_segundos(lote_10k):
    inicio = time.perf_counter()
    nivel, recomendacao, detalhes = calcular_matriz_lote(lote_10k)
    duracao = time.perf_counter() - inicio

    print(f"\n[CQ06] {QTD_METADADOS} metadados calculados em {duracao:.3f}s (limite {LIMITE_SEGUNDOS}s)")

    # Desempenho (CQ06)
    assert duracao <= LIMITE_SEGUNDOS, f"Cálculo levou {duracao:.3f}s, acima do limite de {LIMITE_SEGUNDOS}s"

    # Corretude: rápido não basta, o resultado tem que estar certo
    assert len(detalhes) == QTD_METADADOS
    assert {d["id_metadado"] for d in detalhes} == {m["id"] for m in lote_10k}
    assert nivel == max(d["nivel_risco"] for d in detalhes)
    assert recomendacao

    # O lote sintético deve exercitar todos os níveis de risco do motor
    niveis_presentes = {d["nivel_risco"] for d in detalhes}
    assert niveis_presentes == {n.value for n in NivelRisco}
