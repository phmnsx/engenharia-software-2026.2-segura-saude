CREATE TABLE IF NOT EXISTS outbox_messages (
    id VARCHAR PRIMARY KEY,
    queue_name VARCHAR NOT NULL,
    payload JSONB NOT NULL,
    status VARCHAR DEFAULT 'PENDENTE',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Controle de bloqueio de login (RF003 / feat-7b).
-- Fica no banco compartilhado pelos 3 gateways para que a contagem de falhas
-- seja única, independentemente de qual gateway o nginx escolher.
CREATE TABLE IF NOT EXISTS login_attempts (
    email VARCHAR PRIMARY KEY,
    failed_count INT NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
