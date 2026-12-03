-- Banco PostgreSQL sintético externo simulado do hospital (D01, ASR03, RF006)
-- Contém exclusivamente estrutura e dados sintéticos (sem PII/PHI reais).

CREATE TABLE IF NOT EXISTS pacientes_sinteticos (
    id UUID PRIMARY KEY,
    nome_completo VARCHAR(150) NOT NULL,
    cpf_ficticio VARCHAR(14) NOT NULL,
    telefone_contato VARCHAR(20),
    data_nascimento DATE
);

COMMENT ON COLUMN pacientes_sinteticos.nome_completo IS '{"categoria": "Pessoal", "temporalidade": "5 anos", "criptografado": false, "atores_com_acesso": ["medico", "recepcao"]}';
COMMENT ON COLUMN pacientes_sinteticos.cpf_ficticio IS '{"categoria": "Pessoal", "temporalidade": "5 anos", "criptografado": true, "atores_com_acesso": ["medico"]}';

CREATE TABLE IF NOT EXISTS prontuarios_clinicos (
    id UUID PRIMARY KEY,
    paciente_id UUID NOT NULL REFERENCES pacientes_sinteticos(id),
    cid10_diagnostico VARCHAR(20) NOT NULL,
    prescricao_medica TEXT,
    crm_responsavel VARCHAR(30) NOT NULL,
    data_atendimento TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON COLUMN prontuarios_clinicos.cid10_diagnostico IS '{"categoria": "Sensível", "temporalidade": "20 anos", "criptografado": false, "atores_com_acesso": ["medico", "enfermeiro", "terceiro_pesquisa"]}';
COMMENT ON COLUMN prontuarios_clinicos.prescricao_medica IS '{"categoria": "Sensível", "temporalidade": "20 anos", "criptografado": true, "atores_com_acesso": ["medico", "enfermeiro"]}';

CREATE TABLE IF NOT EXISTS exames_laboratoriais (
    id UUID PRIMARY KEY,
    prontuario_id UUID NOT NULL REFERENCES prontuarios_clinicos(id),
    tipo_exame VARCHAR(100) NOT NULL,
    laudo_resultado TEXT,
    data_coleta TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON COLUMN exames_laboratoriais.laudo_resultado IS '{"categoria": "Sensível", "temporalidade": "20 anos", "criptografado": true, "atores_com_acesso": ["medico", "laboratorio"]}';

CREATE TABLE IF NOT EXISTS telemetria_leitos (
    id UUID PRIMARY KEY,
    codigo_leito VARCHAR(20) NOT NULL,
    temperatura_sala NUMERIC(4,1),
    ocupado BOOLEAN NOT NULL DEFAULT FALSE
);

COMMENT ON COLUMN telemetria_leitos.codigo_leito IS '{"categoria": "Técnico", "temporalidade": "2 anos", "criptografado": false, "atores_com_acesso": ["enfermagem"]}';

-- Usuário somente leitura para o conector do SeguraSaúde (privilégio mínimo)
-- A senha vem da variável de ambiente HOSPITAL_READER_PASSWORD do contêiner (definida no compose/.env).
\getenv hospital_reader_pwd HOSPITAL_READER_PASSWORD
CREATE ROLE hospital_reader LOGIN PASSWORD :'hospital_reader_pwd';
GRANT USAGE ON SCHEMA public TO hospital_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO hospital_reader;
