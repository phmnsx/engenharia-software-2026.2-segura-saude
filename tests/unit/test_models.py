from unittest.mock import MagicMock, patch
import uuid

import pytest
from pydantic import ValidationError
from app.models import Metadados, LoteMetadados, MatrizDeRisco, NivelRisco
from app.servico_metadados import ingerir_lote_metadados, obter_lote


def test_metadados_criacao_basica():
    m = Metadados(origem="tabela_pacientes", temporalidade="5 anos", crm_responsavel="CRM-SE-12345")
    assert m.id is not None
    assert m.criptografado is False
    assert m.atores_com_acesso == []


def test_metadados_campos_opcionais_ausentes():
    m = Metadados(origem="tabela_consultas", temporalidade="10 anos", crm_responsavel="CRM-SE-99999")
    assert m.tipo_dado is None
    assert m.categoria is None
    assert m.base_legal is None


def test_metadados_com_todos_campos():
    m = Metadados(
        origem="tabela_exames",
        temporalidade="20 anos",
        crm_responsavel="CRM-SE-11111",
        tipo_dado="VARCHAR(10)",
        categoria="Sensível",
        base_legal="Legítimo Interesse",
        criptografado=True,
        atores_com_acesso=["médico", "analista"],
    )
    assert m.base_legal == "Legítimo Interesse"
    assert len(m.atores_com_acesso) == 2
    assert m.criptografado is True


def test_metadados_sem_campos_obrigatorios_falha():
    with pytest.raises(ValidationError):
        Metadados(tipo_dado="VARCHAR(11)")


def test_metadados_ids_unicos():
    m1 = Metadados(origem="tabela_a", temporalidade="1 ano", crm_responsavel="CRM-SE-00001")
    m2 = Metadados(origem="tabela_b", temporalidade="1 ano", crm_responsavel="CRM-SE-00002")
    assert m1.id != m2.id


def test_lote_metadados_criacao_basica():
    lote = LoteMetadados(nome_lote="Lote Sintético A", base_legal="Consentimento")
    assert lote.id is not None
    assert lote.metadados == []
    assert lote.data_criacao is not None


def test_lote_metadados_agrega_metadados():
    m1 = Metadados(origem="tabela_pacientes", temporalidade="5 anos", crm_responsavel="CRM-SE-11111")
    m2 = Metadados(origem="tabela_consultas", temporalidade="10 anos", crm_responsavel="CRM-SE-22222")
    lote = LoteMetadados(
        nome_lote="Lote Sintético B",
        base_legal="Consentimento",
        metadados=[m1, m2],
    )
    assert len(lote.metadados) == 2
    assert lote.base_legal == "Consentimento"


def test_lote_sem_base_legal_falha():
    with pytest.raises(ValidationError):
        LoteMetadados(nome_lote="Sem Base Legal")


def test_lote_ids_diferentes():
    l1 = LoteMetadados(nome_lote="A", base_legal="Consentimento")
    l2 = LoteMetadados(nome_lote="B", base_legal="Consentimento")
    assert l1.id != l2.id


def test_matriz_de_risco_criacao():
    lote = LoteMetadados(nome_lote="Lote Sintético C", base_legal="Consentimento")
    matriz = MatrizDeRisco(
        id_lote=lote.id,
        nivel_risco=NivelRisco.ALTO,
        recomendacao_acao="Criptografar dado antes de armazenar",
    )
    assert matriz.nivel_risco == NivelRisco.ALTO
    assert matriz.id_lote == lote.id
    assert matriz.data_hora is not None


def test_nivel_risco_valores_int():
    assert NivelRisco.BAIXO == 0
    assert NivelRisco.MEDIO == 1
    assert NivelRisco.ALTO == 2
    assert NivelRisco.CRITICO == 3


def test_nivel_risco_todos_validos():
    for nivel in [NivelRisco.BAIXO, NivelRisco.MEDIO, NivelRisco.ALTO, NivelRisco.CRITICO]:
        m = MatrizDeRisco(id_lote="lote-sintetico-123", nivel_risco=nivel, recomendacao_acao="ação")
        assert m.nivel_risco == nivel


def test_nivel_risco_invalido_falha():
    with pytest.raises(ValidationError):
        MatrizDeRisco(id_lote="lote-123", nivel_risco="Desconhecido", recomendacao_acao="x")


def test_models_rejeitam_strings_vazias():
    with pytest.raises(ValidationError):
        LoteMetadados(nome_lote="Lote", base_legal="   ")
    with pytest.raises(ValidationError):
        LoteMetadados(nome_lote="   ", base_legal="Consentimento")
    with pytest.raises(ValidationError):
        Metadados(origem="  ", temporalidade="5 anos", crm_responsavel="CRM-1")


def test_models_normalizam_uuid_e_json_de_banco():
    lote_uuid = uuid.uuid4()
    meta_uuid = uuid.uuid4()
    matriz_uuid = uuid.uuid4()

    meta = Metadados(
        id=meta_uuid,
        id_lote=lote_uuid,
        origem="pacientes",
        temporalidade="5 anos",
        crm_responsavel="CRM-1",
        atores_com_acesso='["medico", "enfermeiro"]',
    )
    lote = LoteMetadados(
        id=lote_uuid,
        nome_lote="Lote DB",
        base_legal="Tutela da Saúde",
        metadados=[meta],
    )
    matriz = MatrizDeRisco(
        id=matriz_uuid,
        id_lote=lote_uuid,
        nivel_risco=2,
        recomendacao_acao="Criptografar",
        detalhes='[{"origem": "pacientes", "nivel_risco": 2}]',
    )

    assert lote.id == str(lote_uuid)
    assert lote.metadados[0].id == str(meta_uuid)
    assert lote.metadados[0].atores_com_acesso == ["medico", "enfermeiro"]
    assert matriz.id == str(matriz_uuid)
    assert matriz.nivel_risco == NivelRisco.ALTO
    assert matriz.detalhes == [{"origem": "pacientes", "nivel_risco": 2}]


def test_ingerir_lote_metadados_rejeita_metadado_invalido_antes_do_banco():
    payload = {
        "nome_lote": "Lote Invalido",
        "base_legal": "Consentimento",
        "metadados": [{"temporalidade": "5 anos", "crm_responsavel": "CRM-1"}],
    }
    with patch("app.servico_metadados.get_connection") as mock_conn:
        with pytest.raises(ValueError, match="LoteMetadados"):
            ingerir_lote_metadados(payload)
        mock_conn.assert_not_called()


def test_ingerir_lote_metadados_usa_executemany_e_persiste_lote_validado():
    payload = {
        "id_lote": str(uuid.uuid4()),
        "nome_lote": "Lote Válido",
        "base_legal": "Tutela da Saúde",
        "metadados": [
            {
                "origem": "prontuarios.cid",
                "temporalidade": "20 anos",
                "crm_responsavel": "CRM-SE-10",
            },
            {
                "origem": "pacientes.cpf",
                "temporalidade": "5 anos",
                "crm_responsavel": "CRM-SE-10",
            },
        ],
    }
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [{"id": payload["id_lote"]}]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    with patch("app.servico_metadados.get_connection") as mock_get_conn, \
         patch("app.servico_metadados.SessionLocal") as mock_session_cls, \
         patch("app.servico_metadados.send_system_log"):
        mock_get_conn.return_value.__enter__.return_value = mock_conn
        mock_session_cls.return_value.__enter__.return_value = MagicMock()

        res = ingerir_lote_metadados(payload)

    assert res == {"id": payload["id_lote"], "total_metadados": 2}
    assert mock_cur.executemany.called
    assert len(mock_cur.executemany.call_args.args[1]) == 2
    assert mock_conn.commit.called


def test_obter_lote_retorna_instancia_lote_metadados():
    lote_uuid = uuid.uuid4()
    meta_uuid = uuid.uuid4()
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = {
        "id": lote_uuid,
        "nome_lote": "Lote Consulta",
        "base_legal": "Consentimento",
        "analista_responsavel": "ana",
        "data_criacao": "2026-12-01T10:00:00Z",
    }
    mock_cur.fetchall.return_value = [
        {
            "id": meta_uuid,
            "id_lote": lote_uuid,
            "origem": "pacientes.nome",
            "temporalidade": "5 anos",
            "crm_responsavel": "CRM-1",
            "atores_com_acesso": '["medico"]',
        }
    ]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    with patch("app.servico_metadados.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__.return_value = mock_conn
        lote = obter_lote(str(lote_uuid))

    assert isinstance(lote, LoteMetadados)
    assert lote.id == str(lote_uuid)
    assert len(lote.metadados) == 1
    assert isinstance(lote.metadados[0], Metadados)
    assert lote.metadados[0].atores_com_acesso == ["medico"]
