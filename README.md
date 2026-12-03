# SeguraSaúde

Plataforma para ingestão de metadados hospitalares, cálculo de **Matriz de Risco de Privacidade (LGPD)** e registro de **auditoria imutável (append-only / WORM)**.

---

## Arquitetura do Sistema

O projeto é estruturado em microsserviços orquestrados via Docker Compose, utilizando o padrão **Transactional Outbox** com **RabbitMQ** para desacoplar e garantir resiliência nas operações de escrita:

- **Nginx (`nginx`)**: Proxy reverso e balanceador de carga na porta `8080`.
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
- Portas livres no host: `8080`, `8082` e `8005`
- *(Opcional, apenas para rodar testes no host)* **Python 3.11+**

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
| **Aplicação Web (Frontend)** | `http://localhost:8080/app/` |
| **API Gateway (Swagger / OpenAPI)** | `http://localhost:8080/docs` |
| **Status do Gateway e RabbitMQ** | `http://localhost:8080/status` |
| **Log Service (direto)** | `http://localhost:8005/logs/audit` |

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
| **Analista** | `analista@segurasaude.local` | `Analista@123` | Dashboard, Formulário de Lote, Upload (`.csv`/`.json`), Detalhes do Lote |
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
python -m venv .venv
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
