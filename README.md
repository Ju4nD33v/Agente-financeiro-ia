# Agente de Conciliação Financeira e Fiscal IA

SaaS multiempresa (FastAPI + PostgreSQL) para conciliação bancária, financeira e fiscal com regras determinísticas, IA e revisão humana. Interface web em `/app`.

## Módulos

| Módulo | O que faz | Onde |
|---|---|---|
| 1. Documentos | CSV, OFX, XLSX/XLS, XML (NF-e, NFC-e, NFS-e nacional e ABRASF), PDF (extrato, boleto, comprovante, DANFE), JPG/PNG (IA opcional) com conferência humana quando a extração é incerta | `app/services/document_processor/`, `/documents` |
| 2. Conciliação bancária | Exata, provável, divergente, duplicidade, 1:N e N:1 manual, desfazer, transações em aberto, bloqueio de reconciliação repetida | `app/services/reconciliation_*.py`, `/reconciliations` |
| 3. Receita Federal (CBS) | Débitos, créditos, pagamentos, recolhimento pelo adquirente, guias (DARF), sincronização incremental, log de cada chamada. **Não substitui a apuração oficial** | `app/services/integrations/receita_federal/`, `/tax` |
| 4. Conciliação fiscal | Nota sem pagamento, pagamento sem nota, valor divergente, CBS vencida, pagamento de CBS sem saída no banco, CBS das notas × débito apurado | `app/services/fiscal/`, `/fiscal` |
| 5. Contas a pagar e receber | Lançamentos, recorrência, parcelas a partir de NF-e/boleto, sugestão de baixa pelo extrato, inadimplência, despesas recorrentes | `app/services/financial/`, `/financial` |
| 6. Agente de IA | Perguntas em português respondidas só com dados do sistema (LLM com ferramentas de consulta, ou motor de regras sem IA) | `app/services/agent/`, `/ai-agent` |
| 7. Painel e relatórios | Indicadores e 7 relatórios em JSON, PDF e Excel | `app/services/reports/`, `/dashboard`, `/reports` |
| 8. Integrações | Conectores independentes: Receita CBS, Open Finance (agregador), NF-e (provedor de XML), NFS-e nacional (ADN), ERP/contábil genérico | `app/services/integrations/`, `/integrations` |
| 9. Gestão multiempresa | Owner, admin, accountant e user (somente leitura); acesso por empresa; convites; histórico | `app/permissions.py`, `/tenants` |
| 10. Segurança | JWT com refresh rotativo, logout global, credenciais cifradas (Fernet), RLS no PostgreSQL, logs de IA e de APIs, rate limiting, backups, automações | ver [docs/PERMISSOES.md](docs/PERMISSOES.md) |
| Comercialização | Planos, teste grátis, limites de uso, troca/cancelamento e webhook de pagamento assinado | `app/services/billing.py`, `/billing` |

Estado do projeto, problemas conhecidos e roadmap: [docs/AUDITORIA_E_ROADMAP.md](docs/AUDITORIA_E_ROADMAP.md). Permissões, isolamento e auditoria: [docs/PERMISSOES.md](docs/PERMISSOES.md).

## Ambiente de desenvolvimento

```bash
cp .env.example .env          # preencha senhas e segredos
docker compose up -d          # PostgreSQL 16 em 127.0.0.1:5432
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head          # usa MIGRATION_DATABASE_URL (dono das tabelas)
```

Crie o usuário restrito da aplicação (uma vez por servidor de banco). A senha vem de variável de ambiente e não é exibida; depois coloque-a no `DATABASE_URL` do `.env`:

```bash
APP_DB_PASSWORD='<senha longa>' MIGRATION_DATABASE_URL='<url do dono>' python scripts/create_app_db_user.py
```

```bash
uvicorn app.main:app --reload
```

> A aplicação **precisa** conectar com o usuário restrito (`DATABASE_URL`). Com o usuário dono ou um superusuário, o PostgreSQL ignora o Row-Level Security. Os testes de integração recusam rodar nessa situação.

Documentação interativa da API: http://127.0.0.1:8000/docs (desligada em produção por padrão).

Interface web: http://127.0.0.1:8000/app/ (crie a conta em "Criar conta").

## Automações (worker)

Processo separado da API, com o mesmo `DATABASE_URL`:

```bash
python -m app.worker            # laço contínuo
```

```bash
python -m app.worker --once     # só o que estiver vencido (para cron)
```

Jobs: sincronizar integrações (6 h), reconciliar pendências fiscais (24 h), alertas de contas vencidas por e-mail (24 h), encerrar assinaturas canceladas (1 h) e limpar sessões expiradas (24 h). Cada execução fica em `job_runs`; um advisory lock evita execução duplicada com mais de um worker.

## Backups

```bash
scripts/backup.sh /caminho/dos/backups
```

Gera `database.dump` (pg_dump) e `storage.tar.gz` com `SHA256SUMS`; usa o usuário dono (`MIGRATION_DATABASE_URL` ou `BACKUP_DATABASE_URL`), apaga backups com mais de `BACKUP_RETENTION_DAYS` (30) e cifra com `gpg` se `BACKUP_GPG_RECIPIENT` estiver definido. Restauração (substitui os dados):

```bash
scripts/restore.sh /caminho/dos/backups/20261208T030000Z --confirm
```

## Integração com a Receita Federal (CBS)

As rotas e campos do conector seguem o modelo de serviços da Apuração Assistida da CBS (débitos, créditos, pagamentos, recolhimento pelo adquirente e guias) e **devem ser conferidos com a documentação oficial vigente** antes do uso em produção: cada integração aceita `config.endpoints`, `config.base_url` e `config.token_url` para ajustar sem mudar código. Para demonstração, `config.sandbox = true` gera dados fictícios marcados como `simulado`. Credenciais (client id/secret e certificado e-CNPJ A1) ficam cifradas e nunca voltam pela API.

## Configuração

Toda a configuração vem de variáveis de ambiente (ou do `.env`), validadas na inicialização por [app/config.py](app/config.py). Valores inválidos impedem a API de subir com mensagem clara. As opções estão comentadas em [.env.example](.env.example).

## Saúde e observabilidade

- `GET /health` — processo no ar (não toca o banco).
- `GET /health/ready` — banco respondendo; `503` caso contrário.
- Logs em JSON no stdout com `request_id` (cabeçalho `X-Request-ID`, também devolvido na resposta). Corpo, query string e cabeçalhos não vão para o log.
- Erro inesperado → `500` genérico com o `request_id` para localizar no log.
- Sentry opcional (`SENTRY_DSN`), sem dados pessoais, corpo de requisição ou variáveis locais.

## Docker

```bash
docker build -t conciliacao-api .
```

Migrations (usuário dono) e depois a API (usuário restrito). No Linux, `--network host` permite usar o banco em `localhost`:

```bash
docker run --rm --network host --env-file .env conciliacao-api alembic upgrade head
```

```bash
docker run --rm --network host --env-file .env -v conciliacao_storage:/data/storage conciliacao-api
```

A imagem roda sem root, com o código somente leitura e `/data/storage` como único diretório gravável. Atrás de proxy reverso, defina `FORWARDED_ALLOW_IPS` com o IP do proxy para o rate limiting ver o IP real do cliente.

## CI

[.github/workflows/ci.yml](.github/workflows/ci.yml): migrations num banco vazio → usuário restrito → `alembic check` → testes com RLS; `pip-audit` das dependências; build da imagem verificando que não roda como root.

## Dependências

`requirements.in` lista as dependências diretas; `requirements.txt` é o lock gerado num ambiente limpo (instruções no topo do `requirements.in`). `requirements-dev.txt` acrescenta as ferramentas de teste.

## Testes

```bash
python -m pytest                      # todos
python -m pytest -m "not integration" # só unitários (sem banco)
python -m pytest tests/integration    # só integração
```

Os testes de integração usam um PostgreSQL real, num banco separado:

- Por padrão `<banco do DATABASE_URL>_test` (ex.: `conciliacao_test`), criado automaticamente; ou defina `TEST_DATABASE_URL` (usuário da aplicação) e `TEST_MIGRATION_DATABASE_URL` (dono). O nome precisa terminar em `_test`.
- O dono cria o banco e aplica as migrations; os testes rodam com o usuário restrito, então o Row-Level Security vale em toda a suíte.
- O schema é apagado e recriado **somente pelas migrations** a cada execução — se uma migration quebrar, os testes quebram.
- Cada teste roda numa transação desfeita no final; arquivos enviados vão para um diretório temporário. O banco e o `private_storage` de desenvolvimento não são tocados.
- Nenhum teste chama a OpenAI. Onde o fluxo de IA é testado, só a chamada HTTP é substituída.

- Integrações externas são testadas com `httpx.MockTransport` (`app/services/integrations/registry.TEST_TRANSPORTS`); nenhuma chamada sai para a internet.

Se um bug conhecido ganhar teste antes da correção, marque-o com `xfail(strict=True)`: quando for corrigido o teste passa a "falhar" como `XPASS`, avisando para remover a marcação.
