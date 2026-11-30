# Agente de Conciliação Bancária IA

API (FastAPI + PostgreSQL) para conciliação bancária com regras determinísticas, sugestões por IA e revisão humana.

Estado do projeto, problemas conhecidos e roadmap: [docs/AUDITORIA_E_ROADMAP.md](docs/AUDITORIA_E_ROADMAP.md).

## Ambiente de desenvolvimento

```bash
cp .env.example .env          # preencha senhas e segredos
docker compose up -d          # PostgreSQL 16 em 127.0.0.1:5432
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Documentação interativa da API: http://127.0.0.1:8000/docs

## Testes

```bash
python -m pytest                      # todos
python -m pytest -m "not integration" # só unitários (sem banco)
python -m pytest tests/integration    # só integração
```

Os testes de integração usam um PostgreSQL real, num banco separado:

- Por padrão `<banco do DATABASE_URL>_test` (ex.: `conciliacao_test`), criado automaticamente; ou defina `TEST_DATABASE_URL`. O nome precisa terminar em `_test`.
- O schema é apagado e recriado **somente pelas migrations** a cada execução — se uma migration quebrar, os testes quebram.
- Cada teste roda numa transação desfeita no final; arquivos enviados vão para um diretório temporário. O banco e o `private_storage` de desenvolvimento não são tocados.
- Nenhum teste chama a OpenAI. Onde o fluxo de IA é testado, só a chamada HTTP é substituída.

Testes marcados com `xfail` descrevem **bugs conhecidos** (código P* do roadmap). Eles usam `strict=True`: quando o bug for corrigido o teste passa a "falhar" como `XPASS`, avisando para remover a marcação.
