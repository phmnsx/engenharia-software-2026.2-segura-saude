"""
Conector e serviço de extração de metadados do banco PostgreSQL sintético
hospitalar (RF006, ASR03, D01, CQ03).
"""

from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Optional
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.db import get_connection
from app.models import LoteMetadados, Metadados
from app.motor_risco import classificar_sensibilidade
from common.outbox.db import SessionLocal
from common.outbox.log.logging import send_system_log
from common.outbox.models.outbox import OutboxMessage

logger = logging.getLogger(__name__)

DEFAULT_HOSPITAL_DB_URL = os.getenv(
    "HOSPITAL_DB_URL",
    "postgresql://hospital_reader:hospital_reader_pass@hospital-db:5432/segurasaude_hospital_sintetico",
)
EXTRACAO_TIMEOUT_SEGUNDOS = int(os.getenv("HOSPITAL_DB_TIMEOUT", "3"))

TERMOS_ERRO_AUTENTICACAO_OU_BANCO = (
    "password authentication failed",
    "authentication failed",
    "role ",
    "database ",
    "does not exist",
    "permission denied",
)


class ExtracaoErro(Exception):
    """Erro base de extração do banco sintético."""

    status_code: int = 503
    codigo: str = "CQ03_ERRO_EXTRACAO"

    def __init__(self, mensagem: str, detalhe: str):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.detalhe = detalhe

    def to_detail(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "mensagem": self.mensagem,
            "detalhe": self.detalhe,
            "lotes_parciais": 0,
        }


class ExtracaoConexaoError(ExtracaoErro):
    """Falha de rede/indisponibilidade do banco hospitalar externo (HTTP 503)."""

    status_code = 503
    codigo = "CQ03_BANCO_INDISPONIVEL"


class ExtracaoAutenticacaoOuConsultaError(ExtracaoErro):
    """Credenciais inválidas ou falha de consulta no banco externo (HTTP 502)."""

    status_code = 502
    codigo = "CQ03_ERRO_BANCO_EXTERNO"


class ExtracaoPersistenciaError(ExtracaoErro):
    """Falha na persistência atômica no SeguraSaúde após rollback estrito (HTTP 502)."""

    status_code = 502
    codigo = "CQ03_FALHA_PERSISTENCIA"


def _registrar_erro_outbox(service_name: str, mensagem: str, context: dict[str, Any]) -> None:
    try:
        with SessionLocal() as db:
            send_system_log(
                db=db,
                service_name=service_name,
                level="ERROR",
                message=mensagem,
                context=context,
            )
    except Exception as log_exc:
        logger.error(f"Falha ao registrar erro de extração no Outbox: {log_exc}")


class ConectorBancoHospitalar:
    """
    Conector exclusivo para o banco PostgreSQL sintético externo do hospital (D01, ASR03).
    """

    def __init__(self, timeout: int = EXTRACAO_TIMEOUT_SEGUNDOS):
        url = os.getenv("HOSPITAL_DB_URL", DEFAULT_HOSPITAL_DB_URL).strip()
        if not url.startswith(("postgresql://", "postgres://")):
            raise ExtracaoAutenticacaoOuConsultaError(
                mensagem="Conexão permitida exclusivamente para banco PostgreSQL sintético (D01).",
                detalhe="Esquema de conexão inválido.",
            )
        self.url_conexao = url
        self.timeout = timeout

    def conectar(self):
        try:
            return psycopg.connect(
                self.url_conexao,
                row_factory=dict_row,
                connect_timeout=self.timeout,
            )
        except psycopg.OperationalError as exc:
            msg_lower = str(exc).lower()
            if any(termo in msg_lower for termo in TERMOS_ERRO_AUTENTICACAO_OU_BANCO):
                raise ExtracaoAutenticacaoOuConsultaError(
                    mensagem="Falha de autenticação ou banco inexistente no PostgreSQL sintético externo.",
                    detalhe=str(exc),
                ) from exc
            raise ExtracaoConexaoError(
                mensagem="Banco PostgreSQL sintético do hospital indisponível no momento.",
                detalhe=str(exc),
            ) from exc
        except (TimeoutError, OSError, psycopg.Error) as exc:
            raise ExtracaoConexaoError(
                mensagem="Não foi possível estabelecer conexão com o banco sintético do hospital.",
                detalhe=str(exc),
            ) from exc

    def ler_dicionario_dados(self, schema_name: str = "public") -> tuple[list[dict], dict[str, list[str]]]:
        """Lê colunas do information_schema e privilégios de tabela do banco externo."""
        with self.conectar() as conn, conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    SELECT
                        c.table_name,
                        c.column_name,
                        c.data_type,
                        c.is_nullable,
                        pg_catalog.col_description(cls.oid, c.ordinal_position) AS column_comment
                    FROM information_schema.columns c
                    JOIN information_schema.tables t
                        ON t.table_schema = c.table_schema
                        AND t.table_name = c.table_name
                    LEFT JOIN pg_catalog.pg_namespace ns
                        ON ns.nspname = c.table_schema
                    LEFT JOIN pg_catalog.pg_class cls
                        ON cls.relnamespace = ns.oid
                        AND cls.relname = c.table_name
                    WHERE c.table_schema = %s
                      AND t.table_type = 'BASE TABLE'
                    ORDER BY c.table_name, c.ordinal_position;
                    """,
                    (schema_name,),
                )
                colunas = cur.fetchall()

                cur.execute(
                    """
                    SELECT table_name, grantee
                    FROM information_schema.table_privileges
                    WHERE table_schema = %s
                      AND privilege_type = 'SELECT'
                      AND grantee NOT IN ('PUBLIC', 'postgres');
                    """,
                    (schema_name,),
                )
                privilegios = cur.fetchall()
            except psycopg.Error as exc:
                raise ExtracaoAutenticacaoOuConsultaError(
                    mensagem="Erro ao consultar o dicionário de dados do banco sintético externo.",
                    detalhe=str(exc),
                ) from exc

        atores_por_tabela: dict[str, list[str]] = {}
        for row in privilegios:
            tabela = row["table_name"]
            atores_por_tabela.setdefault(tabela, [])
            if row["grantee"] not in atores_por_tabela[tabela]:
                atores_por_tabela[tabela].append(row["grantee"])

        return colunas, atores_por_tabela


def _construir_metadado_coluna(
    coluna: dict[str, Any],
    base_legal_lote: str,
    atores_tabela: Optional[list[str]] = None,
    crm_padrao: str = "CRM-HOSPITAL-EXT",
    id_lote: Optional[str] = None,
) -> Metadados:
    """Constrói e valida a entidade Metadados a partir de information_schema.columns."""
    tabela = coluna["table_name"]
    nome_col = coluna["column_name"]
    tipo_sql = coluna.get("data_type") or "unknown"
    comentario_bruto = coluna.get("column_comment")

    dica: dict[str, Any] = {}
    if isinstance(comentario_bruto, str) and comentario_bruto.strip().startswith("{"):
        try:
            parsed = json.loads(comentario_bruto)
            if isinstance(parsed, dict):
                dica = parsed
        except json.JSONDecodeError:
            dica = {}

    peso, _ = classificar_sensibilidade(origem=tabela, tipo_dado=nome_col)
    if peso == 3:
        categoria_padrao, temp_padrao = "Sensível", "20 anos"
    elif peso == 2:
        categoria_padrao, temp_padrao = "Pessoal", "5 anos"
    else:
        categoria_padrao, temp_padrao = "Técnico", "2 anos"

    atores = dica.get("atores_com_acesso")
    if not isinstance(atores, list):
        atores = list(atores_tabela or [])

    return Metadados(
        id_lote=id_lote,
        origem=f"{tabela}.{nome_col}",
        temporalidade=str(dica.get("temporalidade") or temp_padrao),
        crm_responsavel=str(dica.get("crm_responsavel") or crm_padrao),
        tipo_dado=str(dica.get("tipo_dado") or f"{nome_col} ({tipo_sql})"),
        categoria=str(dica.get("categoria") or categoria_padrao),
        base_legal=str(dica.get("base_legal") or base_legal_lote),
        criptografado=bool(dica.get("criptografado", False)),
        atores_com_acesso=[str(a) for a in atores if str(a).strip()],
    )


def converter_coluna_para_metadado(
    coluna: dict[str, Any],
    base_legal_lote: str,
    atores_tabela: Optional[list[str]] = None,
    crm_padrao: str = "CRM-HOSPITAL-EXT",
) -> dict[str, Any]:
    """Converte um registro de information_schema.columns em dicionário validado de Metadados."""
    return _construir_metadado_coluna(
        coluna=coluna,
        base_legal_lote=base_legal_lote,
        atores_tabela=atores_tabela,
        crm_padrao=crm_padrao,
    ).model_dump()


def executar_extracao_banco_sintetico(
    base_legal: str,
    nome_lote: Optional[str] = None,
    analista_responsavel: Optional[str] = None,
    schema_name: str = "public",
) -> dict[str, Any]:
    """
    Executa extração completa do banco sintético hospitalar com persistência
    transacional atômica e rollback estrito em caso de erro (RF006, ASR03, CQ03).
    """
    if not base_legal or not str(base_legal).strip():
        raise ValueError("Base legal é obrigatória (RN01).")

    base_legal_limpa = str(base_legal).strip()
    nome_lote_final = (
        (nome_lote or "").strip()
        or f"Extração Banco Sintético ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')})"
    )

    try:
        conector = ConectorBancoHospitalar()
        colunas, atores_por_tabela = conector.ler_dicionario_dados(schema_name=schema_name)
    except ExtracaoErro as exc:
        _registrar_erro_outbox(
            service_name="matriz-service",
            mensagem=f"Falha na extração do banco sintético hospitalar ({exc.codigo}): {exc.mensagem}",
            context={"codigo": exc.codigo, "detalhe": exc.detalhe, "schema": schema_name},
        )
        raise

    if not colunas:
        exc = ExtracaoAutenticacaoOuConsultaError(
            mensagem=f"Nenhuma tabela ou coluna encontrada no schema '{schema_name}'.",
            detalhe="Dicionário de dados vazio.",
        )
        _registrar_erro_outbox(
            service_name="matriz-service",
            mensagem=f"Extração abortada: {exc.mensagem}",
            context={"codigo": exc.codigo, "schema": schema_name},
        )
        raise exc

    lote_id = str(uuid4())
    metadados_objetos = [
        _construir_metadado_coluna(
            col,
            base_legal_lote=base_legal_limpa,
            atores_tabela=atores_por_tabela.get(col["table_name"], []),
            id_lote=lote_id,
        )
        for col in colunas
    ]
    lote = LoteMetadados(
        id=lote_id,
        nome_lote=nome_lote_final,
        base_legal=base_legal_limpa,
        analista_responsavel=analista_responsavel,
        metadados=metadados_objetos,
    )

    with get_connection() as conn, conn.cursor() as cur:
        try:
            cur.execute(
                """
                INSERT INTO lotes_metadados (id, nome_lote, base_legal, analista_responsavel)
                VALUES (%s, %s, %s, %s)
                RETURNING id, nome_lote, base_legal, analista_responsavel, data_criacao;
                """,
                (lote.id, lote.nome_lote, lote.base_legal, lote.analista_responsavel),
            )
            lote_row = dict(cur.fetchone())

            cur.executemany(
                """
                INSERT INTO metadados
                    (id, id_lote, origem, temporalidade, crm_responsavel, tipo_dado, categoria, base_legal, criptografado, atores_com_acesso)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                """,
                [
                    (
                        m.id,
                        lote.id,
                        m.origem,
                        m.temporalidade,
                        m.crm_responsavel,
                        m.tipo_dado,
                        m.categoria,
                        m.base_legal,
                        m.criptografado,
                        json.dumps(m.atores_com_acesso),
                    )
                    for m in lote.metadados
                ],
            )

            conn.commit()
        except Exception as exc:
            conn.rollback()
            _registrar_erro_outbox(
                service_name="matriz-service",
                mensagem="Erro ao persistir lote extraído; rollback estrito aplicado.",
                context={"erro": str(exc), "lotes_parciais": 0},
            )
            raise ExtracaoPersistenciaError(
                mensagem="Erro ao persistir lote extraído no banco do SeguraSaúde. Nenhuma alteração foi salva.",
                detalhe=str(exc),
            ) from exc

    with SessionLocal() as db:
        send_system_log(
            db=db,
            service_name="matriz-service",
            level="INFO",
            message=f"Extração do banco sintético concluída: lote '{lote.nome_lote}' ({len(lote.metadados)} metadado(s)).",
            context={"lote_id": lote.id, "total_metadados": len(lote.metadados), "schema": schema_name},
        )
        msg_matriz = OutboxMessage(
            id=str(uuid4()),
            queue_name="matriz_calculo_queue",
            payload={
                "id_lote": lote.id,
                "id_matriz": str(uuid4()),
                "status": "PENDENTE",
            },
        )
        db.add(msg_matriz)
        db.commit()

    data_criacao = lote_row["data_criacao"]
    if isinstance(data_criacao, str):
        data_criacao = datetime.fromisoformat(data_criacao)

    lote_final = lote.model_copy(
        update={
            "id": str(lote_row["id"]),
            "data_criacao": data_criacao,
        }
    )
    resultado = lote_final.model_dump()
    resultado["total_metadados"] = len(lote_final.metadados)
    return resultado
