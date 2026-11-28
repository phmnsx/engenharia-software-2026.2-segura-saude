import pytest
from unittest.mock import MagicMock
from api.controlador_metadados import criar_lote_json
from api.schemas import LoteMetadadosIn

def test_criar_lote_json_salva_no_outbox():
    # Arrange
    payload = LoteMetadadosIn(
        nome_lote="Lote Teste",
        base_legal="Consentimento",
        analista_responsavel="teste",
        metadados=[]
    )
    
    # Simula a sessão do banco SQLAlchemy
    mock_db = MagicMock()

    # Act
    # Chama a rota do Gateway (que agora só salva no outbox)
    resultado = criar_lote_json(payload, db=mock_db)

    # Assert
    # Verifica se a API respondeu o status correto
    assert resultado["status"] == "PROCESSANDO"
    
    # Verifica se o db.add foi chamado (para salvar no Outbox)
    assert mock_db.add.called
    
    # Verifica se o commit foi chamado
    assert mock_db.commit.called