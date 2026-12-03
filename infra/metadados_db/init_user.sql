-- Criação do usuário de aplicação com privilégios limitados
-- A senha vem da variável de ambiente APP_USER_PASSWORD do contêiner (definida no compose/.env).
\getenv app_user_pwd APP_USER_PASSWORD
CREATE ROLE app_user LOGIN PASSWORD :'app_user_pwd';

GRANT USAGE ON SCHEMA public TO app_user;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user;
