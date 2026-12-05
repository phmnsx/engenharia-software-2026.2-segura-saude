"""
Utilitário de parsing e validação de arquivos CSV e JSON de metadados (RF004).
"""

import csv
import io
import json
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from api.schemas import MetadadosIn

COLUNAS_OBRIGATORIAS = ("origem", "temporalidade", "crm_responsavel")
VERDADEIROS = frozenset({"true", "1", "sim", "s", "yes"})
MAX_LINHAS_LOTE = 10_000


def _texto_ou_none(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _para_bool(valor: Any) -> bool:
    if isinstance(valor, bool):
        return valor
    return str(valor or "").strip().lower() in VERDADEIROS


def _para_atores(valor: Any) -> list[str]:
    if isinstance(valor, list):
        return [str(a).strip() for a in valor if str(a).strip()]
    if not valor:
        return []
    return [a.strip() for a in str(valor).split(";") if a.strip()]


def _parse_csv_metadados(texto: str) -> dict[str, Any]:
    linhas_brutas = [
        linha
        for linha in csv.reader(io.StringIO(texto))
        if any(celula.strip() for celula in linha)
    ]
    if len(linhas_brutas) < 2:
        raise HTTPException(
            status_code=400,
            detail="O CSV precisa de cabeçalho e ao menos uma linha de dados.",
        )
    if len(linhas_brutas) - 1 > MAX_LINHAS_LOTE:
        raise HTTPException(
            status_code=400,
            detail=f"Lote excede o limite de {MAX_LINHAS_LOTE} linhas (CQ06).",
        )

    cabecalho = [col.strip().lower() for col in linhas_brutas[0]]
    ausentes = [col for col in COLUNAS_OBRIGATORIAS if col not in cabecalho]
    if ausentes:
        raise HTTPException(
            status_code=400,
            detail=f"Cabeçalho(s) obrigatório(s) ausente(s) no CSV: {', '.join(ausentes)}.",
        )

    indices = {nome: idx for idx, nome in enumerate(cabecalho)}
    itens: list[dict[str, Any]] = []

    for num_linha, linha in enumerate(linhas_brutas[1:], start=2):
        def _pegar(nome: str) -> str:
            idx = indices.get(nome)
            if idx is None or idx >= len(linha):
                return ""
            return linha[idx]

        item = {
            "origem": _pegar("origem").strip(),
            "temporalidade": _pegar("temporalidade").strip(),
            "crm_responsavel": _pegar("crm_responsavel").strip(),
            "tipo_dado": _texto_ou_none(_pegar("tipo_dado")),
            "categoria": _texto_ou_none(_pegar("categoria")),
            "base_legal": _texto_ou_none(_pegar("base_legal")),
            "criptografado": _para_bool(_pegar("criptografado")),
            "atores_com_acesso": _para_atores(_pegar("atores_com_acesso")),
        }

        for col in COLUNAS_OBRIGATORIAS:
            if not item[col]:
                raise HTTPException(
                    status_code=400,
                    detail=f"Linha {num_linha}: campo obrigatório vazio ({col}).",
                )

        itens.append(item)

    return {"metadados": itens}


def _parse_json_metadados(texto: str) -> dict[str, Any]:
    try:
        dados = json.loads(texto)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Arquivo JSON inválido.")

    extras: dict[str, Any] = {}
    if isinstance(dados, list):
        lista_bruta = dados
    elif isinstance(dados, dict) and isinstance(dados.get("metadados"), list):
        lista_bruta = dados["metadados"]
        extras = {
            "nome_lote": dados.get("nome_lote"),
            "base_legal": dados.get("base_legal"),
            "analista_responsavel": dados.get("analista_responsavel"),
        }
    else:
        raise HTTPException(
            status_code=400,
            detail='O JSON deve ser uma lista de metadados ou um objeto com a chave "metadados".',
        )

    if len(lista_bruta) > MAX_LINHAS_LOTE:
        raise HTTPException(
            status_code=400,
            detail=f"Lote excede o limite de {MAX_LINHAS_LOTE} linhas (CQ06).",
        )

    itens_validados: list[dict[str, Any]] = []
    for idx, bruto in enumerate(lista_bruta, start=1):
        if not isinstance(bruto, dict):
            raise HTTPException(
                status_code=400,
                detail=f"Item {idx} do JSON deve ser um objeto de metadado.",
            )
        try:
            modelo = MetadadosIn(**bruto)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Item {idx} inválido no JSON: {exc.errors()[0]['msg']}",
            )
        item = modelo.model_dump()
        for col in COLUNAS_OBRIGATORIAS:
            if not item[col].strip():
                raise HTTPException(
                    status_code=400,
                    detail=f"Item {idx}: campo obrigatório vazio ({col}).",
                )
        itens_validados.append(item)

    return {**extras, "metadados": itens_validados}


def parse_arquivo_metadados(
    filename: str,
    content_type: str | None,
    raw_bytes: bytes,
) -> dict[str, Any]:
    """Valida e converte o conteúdo de um arquivo .csv ou .json em metadados."""
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Arquivo enviado está vazio.")

    try:
        texto = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=400,
            detail="Não foi possível decodificar o arquivo como UTF-8.",
        )

    nome = (filename or "").strip().lower()
    tipo = (content_type or "").split(";")[0].strip().lower()

    if nome.endswith(".csv") or tipo in {"text/csv", "application/csv"}:
        return _parse_csv_metadados(texto)
    if nome.endswith(".json") or tipo in {"application/json", "text/json"}:
        return _parse_json_metadados(texto)

    raise HTTPException(
        status_code=400,
        detail="Formato de arquivo não suportado. Envie um arquivo .json ou .csv.",
    )
