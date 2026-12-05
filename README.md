# SeguraSaúde

Plataforma para ingestão de metadados hospitalares, cálculo de **Matriz de Risco de Privacidade (LGPD)** e registro de **auditoria imutável (append-only / WORM)**.

---

## Arquitetura do Sistema

O projeto é estruturado em microsserviços orquestrados via Docker Compose, utilizando o padrão **Transactional Outbox** com **RabbitMQ** para desacoplar e garantir resiliência nas operações de escrita:

- **Nginx (`nginx`)**: Proxy reverso e balanceador de carga nas portas `8080` (HTTP) e `8443` (HTTPS, TLS 1.3 obrigatório).
  - `/app/` → encaminha para o **Frontend** estático.
  - `/` → balanceia requisições entre 3 réplicas do **API Gateway** (`gateway-1`, `gateway-2`, `gateway-3`).
- **Frontend (`src/frontend`)**: Interface web em HTML, CSS e JavaScript modular (ES Modules) com política CSP estrita.
- **API Gateway (`src/api`)**: FastAPI responsável por autenticação JWT, validação de entrada, gravação no `api-outbox-db` (para operações `POST` assíncronas) e proxy HTTP para consultas (`GET`) e extração.
- **Serviço de Matriz e Metadados (`src/matriz_service`)**: Consome filas de ingestão e cálculo no RabbitMQ, persiste lotes/metadados/matrizes no `metadados-db`, executa o motor de risco LGPD e realiza a extração do dicionário de dados do `hospital-db`.
- **Serviço de Logs (`src/log_service`)**: Consome as filas `logs_auditoria_queue` e `logs_sistema_queue` e grava de forma idempotente no `log-db` (rede interna isolada `log_db_net`), protegido por triggers PostgreSQL que bloqueiam `UPDATE`, `DELETE` e `TRUNCATE`.
- **Mensageria (`rabbitmq`)**: RabbitMQ 4 com filas duráveis e Dead Letter Queues (`<fila>.dlq`).
- **Bancos PostgreSQL 16**:
  - `metadados-db`: `lotes_metadados`, `metadados`, `matrizes_risco`.
  - `log-db`: `audit_logs`, `system_logs`.
  - `hospital-db`: banco sintético hospitalar externo simulado (acesso somente leitura via role `hospital_reader`).
  - `api-outbox-db` e `matriz-outbox-db`: tabelas `outbox_messages` para entrega garantida.

---

## Pré-requisitos

- **Docker** e **Docker Compose v2** (`docker compose`)
- Portas livres no host: `8080`, `8443`, `8082`, `8005`, `5673` (AMQP) e `15672` (painel do RabbitMQ)
- Acesso à internet na primeira subida (o serviço `certs` gera o certificado TLS)
- *(Opcional, apenas para rodar testes no host)* **Python 3.11 ou 3.12**

---

## Instalação e Execução

1. **Clone o repositório e acesse a pasta do projeto:**
   ```bash
   git clone <URL_DO_REPOSITORIO>
   cd engenharia-software-2026.2-segura-saude
   ```

2. **Suba todos os serviços com Docker Compose:**
   ```bash
   docker compose up --build -d --wait
   ```
   > Se o nginx responder `502` logo após a subida, execute `docker compose restart nginx`.

   > No Linux, certifique-se de que o daemon do Docker está ativo (`sudo systemctl enable --now docker`) e que seu usuário pertence ao grupo `docker`.

3. **Verifique o status dos containers:**
   ```bash
   docker compose ps
   ```

4. **Para parar os serviços:**
   ```bash
   docker compose down                  # mantém os volumes dos bancos
   docker compose down -v --remove-orphans  # apaga os volumes e reseta os bancos
   ```

---

## Como Usar

### Acessos Principais

| Serviço | URL |
| :--- | :--- |
| **Aplicação Web (Frontend)** | `https://localhost:8443/app/` |
| **API Gateway (Swagger / OpenAPI)** | `https://localhost:8443/docs` |
| **Status do Gateway e RabbitMQ** | `https://localhost:8443/status` |
| **Painel do RabbitMQ** | `http://localhost:15672` (`guest` / `guest`, ou os valores do `.env`) |
| **Log Service (direto, só no host; exige token de Desenvolvedor)** | `http://localhost:8005/logs/audit` |

> O certificado TLS é autoassinado: o navegador exibe um alerta de segurança e basta aceitar a exceção. A porta `8080` continua atendendo HTTP.

**Todas as páginas:**
```
https://localhost:8443/app/
https://localhost:8443/app/dashboard.html
https://localhost:8443/app/formulario.html
https://localhost:8443/app/upload.html
https://localhost:8443/app/extracao.html
https://localhost:8443/app/lote.html?id=<id do lote>
https://localhost:8443/app/audit-log.html
```

### Credenciais de Login (Ambiente Sintético)

| Perfil | E-mail | Senha | Funcionalidades na UI |
| :--- | :--- | :--- | :--- |
| **Analista** | `analista@segurasaude.local` | `Analista@123` | Dashboard, Formulário de Lote, Upload (`.csv`/`.json`), Extração de Banco Sintético, Detalhes do Lote |
| **Desenvolvedor** | `dev@segurasaude.local` | `Dev@123` | Dashboard, Detalhes do Lote, Audit Log e Logs do Sistema |

### Principais Endpoints da API

- **Autenticação**
  - `POST /auth/login` — Autentica usuário e retorna JWT (`HS256`).
  - `GET /auth/me` — Retorna os dados do usuário autenticado.
- **Metadados**
  - `POST /metadados/lotes` — Ingestão de lote via JSON (exige `base_legal` — RN01).
  - `POST /metadados/lotes/form` — Ingestão via formulário.
  - `POST /metadados/upload` — Upload multipart de arquivo `.csv` ou `.json` (limite de 5 MB e 10.000 linhas).
  - `GET /metadados/lotes` e `GET /metadados/lotes/{lote_id}` — Listagem e consulta de lotes.
- **Extração de Banco Sintético**
  - `POST /extracao/banco-sintetico` — Extrai o dicionário de dados do `hospital-db` (`information_schema`) e persiste atomicamente um novo lote.
- **Matriz de Risco**
  - `POST /matriz/lotes/{lote_id}/calcular` — Enfileira cálculo assíncrono da Matriz de Risco.
  - `GET /matriz/lotes/{lote_id}` — Retorna a Matriz de Risco mais recente do lote (níveis `0` a `3` e recomendações LGPD).
- **Logs**
  - `POST /logs/audit` — Registra `AuditLog` manual com motivo obrigatório.
  - `GET /logs/audit` e `GET /logs/system` — Consulta logs de auditoria e de sistema.

---

## Testes Automatizados

Instale as dependências de teste em um ambiente virtual Python:

```bash
python -m venv .venv   # Windows: py -3.12 -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -r src/api/requirements.txt
pip install pytest pytest-asyncio requests flake8
```

- **Testes unitários e de frontend (não precisam de Docker):**
  ```bash
  pytest tests/unit tests/frontend
  ```

- **Suíte completa (inclui integração e testes de cluster Nginx):**
  ```bash
  docker compose down -v
  pytest tests/
  ```
  > Os testes de integração e infraestrutura gerenciam os containers automaticamente com `docker compose down -v` e `docker compose up`.

---

## Configuração e Limitações Conhecidas

- **Segredos:** sem arquivo `.env`, valem a chave JWT e as senhas padrão de desenvolvimento. Para alterá-las, copie `.env.example` para `.env` e ajuste os valores antes de subir os serviços (senhas de banco só valem na primeira criação dos volumes).
- **Dependências:** as versões estão fixadas nos `requirements.txt` de cada serviço.
- **Segurança:** a criptografia em repouso (RNF002) não foi implementada; o hash de senha usa PBKDF2-SHA256 com usuários fixos (RNF005 parcial). Os dados do projeto são sintéticos.
