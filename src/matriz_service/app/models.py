from datetime import datetime, timezone
from enum import Enum
import json
from typing import Annotated, List, Optional
import uuid

from pydantic import BaseModel, BeforeValidator, Field, field_validator


def _coerce_uuid_str(v: object) -> object:
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


UUIDStr = Annotated[str, BeforeValidator(_coerce_uuid_str)]


def _validar_texto_obrigatorio(v: str) -> str:
    texto = v.strip()
    if not texto:
        raise ValueError("Campo obrigatório não pode ser vazio.")
    return texto


class NivelRisco(int, Enum):
    BAIXO = 0
    MEDIO = 1
    ALTO = 2
    CRITICO = 3


class Metadados(BaseModel):
    id: UUIDStr = Field(default_factory=lambda: str(uuid.uuid4()))
    id_lote: Optional[UUIDStr] = None
    origem: str
    temporalidade: str
    crm_responsavel: str
    tipo_dado: Optional[str] = None
    categoria: Optional[str] = None
    base_legal: Optional[str] = None
    criptografado: bool = False
    atores_com_acesso: List[str] = Field(default_factory=list)

    @field_validator("origem", "temporalidade", "crm_responsavel")
    @classmethod
    def _campos_obrigatorios_nao_vazios(cls, v: str) -> str:
        return _validar_texto_obrigatorio(v)

    @field_validator("atores_com_acesso", mode="before")
    @classmethod
    def _normalizar_atores(cls, v: object) -> object:
        if v is None:
            return []
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return parsed
            except json.JSONDecodeError:
                pass
            return [a.strip() for a in v.split(";") if a.strip()]
        return v


class LoteMetadados(BaseModel):
    id: UUIDStr = Field(default_factory=lambda: str(uuid.uuid4()))
    nome_lote: str
    base_legal: str
    data_criacao: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    analista_responsavel: Optional[str] = None
    metadados: List[Metadados] = Field(default_factory=list)

    @field_validator("nome_lote", "base_legal")
    @classmethod
    def _campos_obrigatorios_nao_vazios(cls, v: str) -> str:
        return _validar_texto_obrigatorio(v)


class MatrizDeRisco(BaseModel):
    id: UUIDStr = Field(default_factory=lambda: str(uuid.uuid4()))
    id_lote: UUIDStr
    nivel_risco: NivelRisco
    data_hora: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    recomendacao_acao: str
    detalhes: Optional[List[dict]] = None

    @field_validator("detalhes", mode="before")
    @classmethod
    def _normalizar_detalhes(cls, v: object) -> object:
        if isinstance(v, str):
            return json.loads(v)
        return v
