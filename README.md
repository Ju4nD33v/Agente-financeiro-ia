# Agente de Conciliação Bancária IA

API (FastAPI + PostgreSQL) para conciliação bancária com regras determinísticas, sugestões por IA e revisão humana.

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

Testes marcados com `xfail` descrevem **bugs conhecidos** (código P* do roadmap). Eles usam `strict=True`: quando o bug for corrigido o teste passa a "falhar" como `XPASS`, avisando para remover a marcação.
