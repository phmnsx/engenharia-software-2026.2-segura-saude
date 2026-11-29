import io
import json
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException, UploadFile
import httpx
import psycopg
import pytest

from api.controlador_extracao import ControladorExtracao
from api.controlador_metadados import upload_lote_arquivo
from api.schemas import ExtracaoBancoIn
from app.servico_extracao import (
    ConectorBancoHospitalar,
    ExtracaoAutenticacaoOuConsultaError,
    ExtracaoConexaoError,
    ExtracaoPersistenciaError,
    converter_coluna_para_metadado,
    executar_extracao_banco_sintetico,
)


def _make_upload(filename: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        headers={"content-type": content_type},
    )


# ── feat-10a: Upload multipart CSV / JSON ───────────────────────────────
@pytest.mark.asyncio
async def test_upload_csv_valido_agenda_no_outbox():
    csv_bytes = (
        "\ufefforigem,temporalidade,crm_responsavel,tipo_dado,categoria,criptografado,atores_com_acesso\n"
        "tabela_pacientes,5 anos,CRM-SE-1001,CPF,Pessoal,sim,medico;enfermeiro\n"
    ).encode("utf-8")
    arquivo = _make_upload("lote.csv", csv_bytes, "text/csv")
    mock_db = MagicMock()

    res = await upload_lote_arquivo(
        arquivo=arquivo,
        nome_lote="Lote CSV",
        base_legal="Tutela da Saúde",
        analista_responsavel="ana",
        db=mock_db,
    )

    assert res["status"] == "PROCESSANDO"
    assert res["total_metadados"] == 1
    assert mock_db.add.called
    outbox_msg = mock_db.add.call_args[0][0]
    item = outbox_msg.payload["metadados"][0]
    assert item["criptografado"] is True
    assert item["atores_com_acesso"] == ["medico", "enfermeiro"]


@pytest.mark.asyncio
async def test_upload_json_valido_com_metadados_e_base_legal():
    payload = {
        "nome_lote": "Lote JSON",
        "base_legal": "Consentimento",
        "metadados": [
            {
                "origem": "prontuarios",
                "temporalidade": "20 anos",
                "crm_responsavel": "CRM-SE-2002",
                "tipo_dado": "CID-10",
            }
        ],
    }
    arquivo = _make_upload("lote.json", json.dumps(payload).encode("utf-8"), "application/json")
    mock_db = MagicMock()

    res = await upload_lote_arquivo(arquivo=arquivo, db=mock_db)

    assert res["nome_lote"] == "Lote JSON"
    assert res["base_legal"] == "Consentimento"
    assert res["total_metadados"] == 1
    assert mock_db.commit.called


@pytest.mark.asyncio
async def test_upload_sem_base_legal_retorna_400():
    csv_bytes = b"origem,temporalidade,crm_responsavel\ntab_a,5 anos,CRM-1\n"
    arquivo = _make_upload("lote.csv", csv_bytes, "text/csv")

    with pytest.raises(HTTPException) as exc:
        await upload_lote_arquivo(arquivo=arquivo, base_legal="   ", db=MagicMock())
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_upload_csv_sem_cabecalho_obrigatorio_retorna_400():
    csv_bytes = b"origem,temporalidade\ntab_a,5 anos\n"
    arquivo = _make_upload("invalido.csv", csv_bytes, "text/csv")

    with pytest.raises(HTTPException) as exc:
        await upload_lote_arquivo(arquivo=arquivo, base_legal="Consentimento", db=MagicMock())
    assert exc.value.status_code == 400
    assert "crm_responsavel" in exc.value.detail


@pytest.mark.asyncio
async def test_upload_json_invalido_retorna_400():
    arquivo = _make_upload("quebrado.json", b"{invalido", "application/json")

    with pytest.raises(HTTPException) as exc:
        await upload_lote_arquivo(arquivo=arquivo, base_legal="Consentimento", db=MagicMock())
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_upload_formato_nao_suportado_retorna_400():
    arquivo = _make_upload("dados.txt", b"qualquer coisa", "text/plain")

    with pytest.raises(HTTPException) as exc:
        await upload_lote_arquivo(arquivo=arquivo, base_legal="Consentimento", db=MagicMock())
    assert exc.value.status_code == 400


# ── feat-10b: Conector e serviço de extração do banco sintético ─────────
def test_conector_rejeita_esquema_nao_postgresql():
    with pytest.raises(ExtracaoAutenticacaoOuConsultaError):
        ConectorBancoHospitalar(db_url="mysql://user:pass@host/db")


def test_converter_coluna_para_metadado_com_comentario_e_heuristica():
    col_sensivel = {
        "table_name": "prontuarios_clinicos",
        "column_name": "cid10_diagnostico",
        "data_type": "character varying",
        "column_comment": '{"categoria": "Sensível", "temporalidade": "20 anos", "criptografado": false, "atores_com_acesso": ["medico", "terceiro_pesquisa"]}',
    }
    m1 = converter_coluna_para_metadado(col_sensivel, base_legal_lote="Tutela da Saúde")
    assert m1["origem"] == "prontuarios_clinicos.cid10_diagnostico"
    assert m1["categoria"] == "Sensível"
    assert m1["temporalidade"] == "20 anos"
    assert m1["atores_com_acesso"] == ["medico", "terceiro_pesquisa"]

    col_pii = {
        "table_name": "pacientes_sinteticos",
        "column_name": "cpf_ficticio",
        "data_type": "character varying",
        "column_comment": None,
    }
    m2 = converter_coluna_para_metadado(col_pii, base_legal_lote="Obrigação Legal", atores_tabela=["hospital_reader"])
    assert m2["categoria"] == "Pessoal"
    assert m2["temporalidade"] == "5 anos"
    assert m2["atores_com_acesso"] == ["hospital_reader"]


def test_executar_extracao_banco_sintetico_persiste_atomicamente():
    colunas_fake = [
        {
            "table_name": "prontuarios_clinicos",
            "column_name": "cid10_diagnostico",
            "data_type": "character varying",
            "column_comment": None,
        }
    ]
    atores_fake = {"prontuarios_clinicos": ["hospital_reader"]}

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = {
        "id": "lote-ext-1",
        "nome_lote": "Lote Extraído",
        "base_legal": "Tutela da Saúde",
        "analista_responsavel": "ana",
        "data_criacao": "2026-11-29T12:00:00Z",
    }
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    mock_session = MagicMock()

    with patch("app.servico_extracao.ConectorBancoHospitalar.ler_dicionario_dados", return_value=(colunas_fake, atores_fake)), \
         patch("app.servico_extracao.get_connection") as mock_get_conn, \
         patch("app.servico_extracao.SessionLocal") as mock_session_cls, \
         patch("app.servico_extracao.send_system_log") as mock_log:
        mock_get_conn.return_value.__enter__.return_value = mock_conn
        mock_session_cls.return_value.__enter__.return_value = mock_session

        res = executar_extracao_banco_sintetico(
            base_legal="Tutela da Saúde",
            nome_lote="Lote Extraído",
            analista_responsavel="ana",
        )

    assert res["id"] == "lote-ext-1"
    assert res["total_metadados"] == 1
    assert mock_conn.commit.called
    assert mock_log.called
    assert mock_session.add.called


# ── feat-10c: Resiliência CQ03, rollback estrito e log de erro ──────────
def test_cq03_banco_hospitalar_offline_aborta_e_registra_log_erro():
    with patch("app.servico_extracao.psycopg.connect", side_effect=psycopg.OperationalError("connection refused")), \
         patch("app.servico_extracao.get_connection") as mock_segura_conn, \
         patch("app.servico_extracao.SessionLocal") as mock_session_cls, \
         patch("app.servico_extracao.send_system_log") as mock_log:
        mock_session_cls.return_value.__enter__.return_value = MagicMock()

        with pytest.raises(ExtracaoConexaoError) as exc:
            executar_extracao_banco_sintetico(base_legal="Tutela da Saúde")

    assert exc.value.status_code == 503
    assert exc.value.to_detail()["lotes_parciais"] == 0
    mock_segura_conn.assert_not_called()
    assert mock_log.called
    assert mock_log.call_args.kwargs["level"] == "ERROR"


def test_cq03_credenciais_invalidas_retorna_502_e_registra_log_erro():
    with patch(
        "app.servico_extracao.psycopg.connect",
        side_effect=psycopg.OperationalError('FATAL: password authentication failed for user "errado"'),
    ), \
         patch("app.servico_extracao.get_connection") as mock_segura_conn, \
         patch("app.servico_extracao.SessionLocal") as mock_session_cls, \
         patch("app.servico_extracao.send_system_log") as mock_log:
        mock_session_cls.return_value.__enter__.return_value = MagicMock()

        with pytest.raises(ExtracaoAutenticacaoOuConsultaError) as exc:
            executar_extracao_banco_sintetico(base_legal="Tutela da Saúde")

    assert exc.value.status_code == 502
    assert exc.value.to_detail()["lotes_parciais"] == 0
    mock_segura_conn.assert_not_called()
    assert mock_log.call_args.kwargs["level"] == "ERROR"


def test_cq03_erro_na_persistencia_executa_rollback_estrito():
    colunas_fake = [
        {"table_name": "t1", "column_name": "c1", "data_type": "text", "column_comment": None}
    ]
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = {
        "id": "lote-1",
        "nome_lote": "Lote",
        "base_legal": "Consentimento",
        "analista_responsavel": None,
        "data_criacao": "2026-11-29T00:00:00Z",
    }
    mock_cur.execute.side_effect = [None, RuntimeError("falha simulada no meio do lote")]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    with patch("app.servico_extracao.ConectorBancoHospitalar.ler_dicionario_dados", return_value=(colunas_fake, {})), \
         patch("app.servico_extracao.get_connection") as mock_get_conn, \
         patch("app.servico_extracao.SessionLocal") as mock_session_cls, \
         patch("app.servico_extracao.send_system_log") as mock_log:
        mock_get_conn.return_value.__enter__.return_value = mock_conn
        mock_session_cls.return_value.__enter__.return_value = MagicMock()

        with pytest.raises(ExtracaoPersistenciaError) as exc:
            executar_extracao_banco_sintetico(base_legal="Consentimento")

    assert exc.value.status_code == 502
    assert mock_conn.rollback.called
    assert not mock_conn.commit.called
    assert mock_log.call_args.kwargs["level"] == "ERROR"


@pytest.mark.asyncio
async def test_controlador_extracao_gateway_trata_servico_indisponivel():
    ctrl = ControladorExtracao(service_url="http://matriz-inexistente:8000")
    payload = ExtracaoBancoIn(base_legal="Tutela da Saúde")
    mock_db = MagicMock()

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=httpx.ConnectError("offline")), \
         patch("api.controlador_extracao.send_system_log") as mock_log:
        with pytest.raises(HTTPException) as exc:
            await ctrl.extrair_banco_sintetico(payload, mock_db)

    assert exc.value.status_code == 503
    assert exc.value.detail["lotes_parciais"] == 0
    assert mock_log.called
