# Concilia IA — Plataforma de Conciliação Financeira e Fiscal

SaaS multiempresa para **conciliação bancária, financeira e fiscal** voltado a escritórios de contabilidade e empresas. Lê extratos, relatórios contábeis e notas fiscais, concilia automaticamente com regras determinísticas e inteligência artificial, consulta a CBS na Receita Federal e deixa cada decisão registrada para revisão humana e auditoria.

O projeto entrega a API (FastAPI + PostgreSQL), uma interface web responsiva para clientes, um portal de desenvolvedores com sandbox, um worker de automações e a gestão comercial de planos, teste grátis e limites de uso.

![Dashboard empresarial com dados fictícios](docs/imagens/dashboard.webp)

---

## Sumário

- [Funcionalidades](#funcionalidades)
- [Telas](#telas)
- [Arquitetura](#arquitetura)
- [Como rodar](#como-rodar)
- [Configuração](#configuração)
- [Automações (worker)](#automações-worker)
- [Integrações](#integrações)
- [Segurança e privacidade](#segurança-e-privacidade)
- [API](#api)
- [Testes e CI](#testes-e-ci)
- [Implantação em produção](#implantação-em-produção)
- [Backups](#backups)
- [Documentação complementar](#documentação-complementar)

---

## Funcionalidades

| Módulo | O que faz |
|---|---|
| **1. Documentos** | Importa CSV, OFX, XLSX/XLS, XML (NF-e, NFC-e, NFS-e nacional e ABRASF), PDF (extrato, boleto, comprovante, DANFE) e JPG/PNG (leitura por IA opcional). Detecta arquivos repetidos e manda extrações incertas para conferência humana. |
| **2. Conciliação bancária** | Casamento exato, provável, divergente e duplicado; agrupamentos 1:N e N:1; aprovar, rejeitar e desfazer; transações em aberto; reprocessamento de pendências sem reconciliar o que já foi fechado. |
| **3. Receita Federal (CBS)** | Débitos, créditos, pagamentos e recolhimento pelo adquirente; emissão de guias; sincronização incremental com log de cada chamada. Apoia a conferência, **não substitui a apuração oficial**. |
| **4. Conciliação fiscal** | Nota sem pagamento, pagamento sem nota, valor divergente, CBS vencida, pagamento de CBS sem saída no banco e CBS das notas × débito apurado. |
| **5. Contas a pagar e receber** | Lançamentos, recorrência, parcelas a partir de NF-e e boleto, baixas parciais, sugestão de baixa pelo extrato, inadimplência e despesas recorrentes. |
| **6. Assistente de IA** | Perguntas em português respondidas só com os dados da empresa: LLM com ferramentas de consulta, ou motor de regras sem custo quando a IA está desligada. |
| **7. Painel e relatórios** | Indicadores, fluxo de caixa, status da conciliação e 7 relatórios em JSON, PDF e Excel. |
| **8. Integrações** | Conectores independentes: Receita Federal (CBS), Open Finance (agregador), NF-e (provedor de XML), NFS-e nacional (ADN) e ERP/contábil genérico. Credenciais cifradas. |
| **9. Gestão multiempresa** | Organizações com várias empresas; perfis proprietário, administrador, contador e usuário (somente leitura); acesso por empresa; convites por e-mail; histórico de auditoria. |
| **10. Segurança** | JWT com refresh rotativo, encerramento de sessões, Row-Level Security no PostgreSQL, rate limiting, logs estruturados, backups cifrados. |
| **Comercialização** | Planos (Essencial, Profissional, Escritório Contábil e Enterprise), teste grátis, limites de uso, troca e cancelamento de plano e webhook de pagamento assinado. |
| **Interface web** | SPA em `/app/`, sem dependências externas, com identidade institucional escura, contexto explícito de organização/empresa, menu móvel, microinterações e CSP estrita. |
| **Portal de desenvolvedores** | `/app/developers/`: sandbox de conciliação em centavos, editor JSON, comparação visual, cenários HTTP simulados, busca rápida e exemplos em cURL, Node/TS, Python e PHP. Não usa dados ou credenciais reais. |

---

## Telas

A interface é servida pela própria API em `/app/`. Empresas, escritórios e desenvolvedores compartilham a mesma identidade visual: fundo escuro `#090B10`, superfícies `#11151F`, verde-esmeralda `#10B981` para ações e confirmação, âmbar para revisão e vermelho para falhas. A marca original azul-violeta da Concilia IA continua no canto superior esquerdo.

| Público | Experiência |
|---|---|
| **Empresas** | Dashboard da empresa selecionada, movimentações, conciliação bancária e fiscal, contas a pagar/receber, documentos, relatórios e assistente. |
| **Escritórios contábeis** | Carteira de clientes em destaque, seleção do cliente e número de empresas acessíveis. Os indicadores pertencem à empresa selecionada, não à carteira consolidada. |
| **Desenvolvedores** | Área separada para experimentar contratos de exemplo, erros, respostas JSON e snippets no sandbox. |

### Interface do cliente

| Login | Dashboard empresarial |
|---|---|
| ![Login Concilia IA](docs/imagens/login.webp) | ![Painel financeiro empresarial](docs/imagens/dashboard.webp) |
| **Documentos** — seleção, upload, revisão e processamento | **Conciliação bancária** — resultados e revisão |
| ![Tela de documentos](docs/imagens/documentos.webp) | ![Tela de conciliação](docs/imagens/conciliacao.webp) |

### Escritórios contábeis

![Dashboard de escritório contábil com carteira de clientes](docs/imagens/dashboard-escritorio.webp)

### Portal de desenvolvedores

![Portal de desenvolvedores Concilia IA, sandbox](docs/imagens/desenvolvedores.webp)

### Versão móvel

<img src="docs/imagens/celular.webp" alt="Dashboard empresarial em um celular" width="300">

As capturas foram feitas em ambiente local com dados fictícios. Todas as telas operacionais compartilham o design system; o menu lateral abre no celular e a interface respeita a preferência de movimento reduzido. Os indicadores mensais usam exclusivamente transações do extrato no período selecionado. Só conciliações exatas, aprovadas ou manuais contam como confirmadas. Divergências ainda não confirmadas são um subconjunto das pendências; o gráfico separa as duas categorias sem duplicar transações. A fila de revisão e os alertas fiscais ficam separados, pois abrangem todos os períodos.

---

## Arquitetura

| Camada | Tecnologia |
|---|---|
| API | Python 3.13, FastAPI, Pydantic v2 |
| Banco | PostgreSQL 16, SQLAlchemy 2, Alembic, Row-Level Security por organização |
| Interface | HTML, CSS e JavaScript puro (sem build), design tokens compartilhados, gráficos em SVG e portal de desenvolvedores estático |
| IA (opcional) | API da OpenAI para conciliação assistida, leitura de imagens e assistente |
| Documentos | openpyxl, xlrd, pypdf, ImageMagick (PNG/JPEG) e defusedxml (XML seguro); relatórios com pypdf e openpyxl |
| Execução | Docker (imagem sem root), worker de automações, GitHub Actions |

```
app/
├── main.py                 # create_app(): rotas, middlewares, CSP, interface em /app
├── config.py               # configuração validada por variáveis de ambiente
├── models.py / schemas.py  # modelos SQLAlchemy e contratos da API
├── permissions.py          # perfis, acesso por empresa e contexto do RLS
├── routes/                 # auth, companies, tenants, documents, transactions, reconciliations,
│                           # financial, fiscal, tax, integrations, ai_agent, reports, billing, audit
├── services/
│   ├── document_processor/ # leitores de CSV, OFX, planilhas, XML, PDF e imagem
│   ├── reconciliation_*.py # motor e regras da conciliação bancária
│   ├── fiscal/             # conciliação fiscal
│   ├── financial/          # contas a pagar e receber
│   ├── integrations/       # conectores (Receita, Open Finance, NF-e, NFS-e, ERP)
│   ├── agent/              # assistente (LLM com ferramentas ou motor de regras)
│   ├── reports/            # painel e relatórios PDF/Excel
│   └── billing.py          # planos, limites e assinatura
├── web/                    # interface do cliente
│   ├── index.html / app.js  # aplicação, rotas e componentes
│   ├── theme.css            # tokens do design system compartilhado
│   ├── styles.css           # layout, componentes e responsividade
│   ├── concilia.webp        # marca da plataforma
│   └── developers/          # playground sandbox: HTML, CSS e módulos JS
└── worker.py               # automações agendadas
migrations/                 # Alembic
scripts/                    # usuário restrito do banco, backup e restauração
tests/                      # testes unitários, integração (PostgreSQL real) e navegador
```

O isolamento entre clientes acontece em duas camadas: na aplicação, cada consulta é filtrada pela empresa autorizada; no banco, políticas de **Row-Level Security** usam `app.tenant_id` da sessão. Mesmo um erro de filtro na aplicação não expõe dados de outra organização.

---

## Como rodar

### Requisitos

- Python 3.13
- Docker (para o PostgreSQL) ou um PostgreSQL 16 instalado
- ImageMagick 6/7, em versão atualizada da distribuição, para validação de PNG/JPEG. A imagem Docker da aplicação já inclui a ferramenta. Sem Docker, instale com `sudo apt-get install imagemagick` (Debian/Ubuntu) ou use o [instalador oficial](https://imagemagick.org/script/download.php) e confira `magick -version` (Windows/macOS) / `convert -version` (Linux). No Windows, adicione `magick.exe` ao PATH.

### Passo a passo

```bash
git clone https://github.com/Ju4nD33v/agente-financeiro-ia.git
```

```bash
cd agente-financeiro-ia
cp .env.example .env
```

Preencha no `.env` pelo menos `POSTGRES_PASSWORD`, as URLs do banco e `JWT_SECRET_KEY`. Para gerar o segredo:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Suba o banco, instale as dependências e aplique as migrations:

```bash
docker compose up -d
```

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
```

Crie o usuário restrito da aplicação (uma vez por servidor de banco) e use a mesma senha no `DATABASE_URL` do `.env`:

```bash
APP_DB_PASSWORD='<senha longa>' MIGRATION_DATABASE_URL='<url do dono>' python scripts/create_app_db_user.py
```

Inicie a API:

```bash
uvicorn app.main:app --reload
```

- Interface de empresas e escritórios: [http://127.0.0.1:8000/app/](http://127.0.0.1:8000/app/) (clique em **Criar conta**).
- Portal para desenvolvedores: [http://127.0.0.1:8000/app/developers/](http://127.0.0.1:8000/app/developers/) (sandbox, sem autenticação ou chamadas financeiras reais).
- OpenAPI/Swagger da API real: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) (desligada em produção por padrão).
- Verificação de disponibilidade: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health).

> A aplicação **precisa** conectar com o usuário restrito (`DATABASE_URL`). Com o usuário dono ou com um superusuário, o PostgreSQL ignora o Row-Level Security; os testes de integração se recusam a rodar nessa situação.

### Windows (PowerShell)

No PowerShell, depois de clonar o projeto, use `Copy-Item .env.example .env` e, para criar e ativar o ambiente virtual:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
docker compose up -d
alembic upgrade head
```

Preencha o `.env` antes de aplicar as migrations. Defina `$env:APP_DB_PASSWORD` e `$env:MIGRATION_DATABASE_URL` com os valores locais antes de executar `python scripts/create_app_db_user.py`. Depois inicie `uvicorn app.main:app --reload`. Abra `http://127.0.0.1:8000/app/` no navegador.

### Primeiro uso

1. Crie a conta escolhendo **Escritório de contabilidade** ou **Empresa**. Leia os Termos de Uso e o Aviso de Privacidade, salve uma cópia se desejar e marque a caixa de aceite. O teste grátis começa após a criação da conta (em produção, o documento precisa ter sido publicado).
2. **Empresa:** informe a razão social e o CNPJ no cadastro; o painel dessa empresa fica disponível após o login. **Escritório:** use **Carteira de clientes** para cadastrar e selecionar as empresas atendidas.
3. Em **Documentos**, envie o extrato bancário e o relatório da contabilidade.
4. Em **Conciliação**, clique em **Executar Conciliação** e revise as abas Pendentes e Divergências.
5. Em **Configurações › Integrações**, conecte a Receita Federal, o Open Finance e os provedores de notas. O **modo demonstração** gera dados fictícios para testar sem credenciais reais.

---

## Configuração

Toda a configuração vem de variáveis de ambiente (ou do `.env`) e é validada na inicialização por [app/config.py](app/config.py). Um valor inválido impede a API de subir, com mensagem clara. Todas as opções estão comentadas em [.env.example](.env.example).

| Variável | Para quê |
|---|---|
| `DATABASE_URL` | Conexão da aplicação, com o usuário restrito |
| `MIGRATION_DATABASE_URL` | Conexão do dono das tabelas, usada por migrations e backups |
| `JWT_SECRET_KEY` | Segredo dos tokens, com no mínimo 32 caracteres |
| `CREDENTIALS_ENCRYPTION_KEY` | Chave Fernet que cifra as credenciais das integrações; obrigatória em produção |
| `APP_BASE_URL` | Endereço público, usado nos links de convite e de redefinição de senha |
| `ENVIRONMENT` | `development`, `test` ou `production` |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Habilitam os recursos de IA |
| `AI_RECONCILIATION_ENABLED`, `AI_DOCUMENT_EXTRACTION_ENABLED`, `AI_AGENT_ENABLED` | Liga cada recurso de IA separadamente |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Envio de e-mails (convites, senha, alertas); sem SMTP, as mensagens vão para o log fora de produção |
| `BILLING_WEBHOOK_SECRET`, `BILLING_ENFORCE_LIMITS`, `TRIAL_DAYS` | Cobrança, limites dos planos e duração do teste grátis |
| `STORAGE_DIR`, `MAX_UPLOAD_BYTES` | Onde os arquivos enviados ficam guardados e o tamanho máximo de envio |
| `CORS_ORIGINS`, `DOCS_ENABLED` | CORS (nunca `*`) e a documentação `/docs` |
| `RATE_LIMIT_*`, `LOGIN_RATE_LIMIT`, `REGISTER_RATE_LIMIT` | Limites de requisições (use Redis com mais de um processo) |
| `LOG_LEVEL`, `LOG_FORMAT`, `SENTRY_DSN` | Logs e monitoramento de erros |

---

## Automações (worker)

O worker é um processo separado da API, com o mesmo `DATABASE_URL`:

```bash
python -m app.worker
```

Para rodar só o que estiver vencido, por exemplo a partir do cron:

```bash
python -m app.worker --once
```

| Job | Frequência |
|---|---|
| Sincronizar integrações | 6 h |
| Reconciliar pendências fiscais | 24 h |
| Alertar contas vencidas por e-mail | 24 h |
| Encerrar assinaturas canceladas | 1 h |
| Limpar sessões expiradas | 24 h |

Cada execução fica registrada em `job_runs`. Um advisory lock do PostgreSQL impede que dois workers rodem o mesmo job ao mesmo tempo.

---

## Integrações

| Conector | Dados |
|---|---|
| **Receita Federal (CBS)** | Débitos, créditos, pagamentos, recolhimento pelo adquirente e guias de pagamento |
| **Open Finance** | Contas e transações bancárias via agregador |
| **NF-e** | XML de notas emitidas e recebidas via provedor |
| **NFS-e nacional** | Notas de serviço pelo Ambiente de Dados Nacional (ADN) |
| **ERP / contábil** | Lançamentos de sistemas contábeis por API genérica |

Cada conector registra todas as chamadas, sincroniza de forma incremental e pode ser testado, sincronizado e desativado pela interface. As credenciais (client id/secret, tokens e certificado e-CNPJ A1) ficam cifradas e nunca voltam pela API.

As rotas e os campos do conector da Receita seguem o modelo de serviços da Apuração Assistida da CBS e **devem ser conferidos com a documentação oficial vigente** antes do uso em produção. Cada integração aceita `config.endpoints`, `config.base_url` e `config.token_url` para ajustes sem mudar código. Com `config.sandbox = true`, o conector gera dados fictícios marcados como `simulado`.

---

## Segurança e privacidade

- **Autenticação:** senhas com Argon2; access token curto e refresh token rotativo, com detecção de reuso; encerramento de uma sessão ou de todas; redefinição de senha por e-mail.
- **Autorização:** perfis por organização e acesso por empresa. O perfil **usuário** é somente leitura. Detalhes em [docs/PERMISSOES.md](docs/PERMISSOES.md).
- **Isolamento:** Row-Level Security no PostgreSQL, com a aplicação conectando por um usuário sem privilégio de ignorar as políticas.
- **Dados sensíveis:** credenciais de integrações cifradas com Fernet; arquivos fora da pasta pública; nada de corpo de requisição, query string ou cabeçalhos nos logs.
- **Imagens:** validador nativo separado, apenas PNG/JPEG, formatos explícitos, sem delegates, limites de resolução, memória, tempo e disco; não há dependência Python Pillow.
- **HTTP:** CSP estrita (sem `unsafe-inline`), cabeçalhos de segurança, CORS restrito e rate limiting no login, no cadastro e no assistente.
- **Auditoria:** histórico de eventos (quem fez o quê e quando), log das chamadas de IA e das APIs externas.
- **Operação:** imagem Docker sem root e com código somente leitura; backups com checksum e cifragem opcional.

### Saúde e observabilidade

- `GET /health`: processo no ar, sem tocar o banco.
- `GET /health/ready`: banco respondendo; devolve `503` caso contrário.
- Logs em JSON no stdout com `request_id` (cabeçalho `X-Request-ID`, também devolvido na resposta).
- Erro inesperado devolve `500` genérico com o `request_id` para localizar no log.
- Sentry opcional (`SENTRY_DSN`), sem dados pessoais.

---

## Termos de uso e privacidade

O cadastro e o aceite de convites exigem manifestação afirmativa quanto aos Termos de Uso B2B e ciência do Aviso de Privacidade. É possível ler o documento em um diálogo e salvar uma cópia; a API exige a versão atual e registra o aceite em auditoria.

**Importante:** a minuta é destinada a desenvolvimento/teste. Novos cadastros e aceites de convite em produção ficam bloqueados até a revisão jurídica e a configuração de `LEGAL_PROVIDER_*`, `LEGAL_SUPPORT_EMAIL`, `LEGAL_PRIVACY_EMAIL` e `LEGAL_TERMS_APPROVED=true`. Não habilite antes de completar o [checklist de publicação](docs/termos-e-privacidade.md). Logins existentes continuam funcionando.

## API

Para cadastro e convites via API, consulte primeiro `GET /legal/terms`, apresente o conteúdo ao usuário e envie `accept_terms: true` e `terms_version` somente após o aceite afirmativo. A versão deve coincidir com a disponibilizada no momento do aceite.

Todas as rotas de dados exigem `Authorization: Bearer <token>`. As rotas de empresa exigem também `X-Company-Id`. A documentação dos contratos reais, com esquemas e exemplos, fica em `/docs` quando habilitada. Os endpoints abaixo pertencem ao backend de produção; não confundir com o sandbox didático.

| Grupo | Rotas principais |
|---|---|
| Termos públicos | `GET /legal/terms` — versão, conteúdo e disponibilidade de cadastro |
| Autenticação | `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/logout-all`, `/auth/me`, `/auth/sessions`, `/auth/change-password`, `/auth/password-reset/*`, `/auth/invitations/accept` |
| Organização | `/companies`, `/tenants/{id}/members`, `/tenants/{id}/invitations`, `/bank-accounts`, `/tenants/{id}/audit-logs` |
| Documentos | `/documents/upload`, `/documents/{id}/process`, `/documents/{id}/extraction`, `/documents/{id}/confirm`, `/documents/{id}/download` |
| Movimentações | `/transactions` (filtros por período, origem, tipo, situação e busca), `/transactions/summary` |
| Conciliação | `/reconciliations`, `/reconciliations/{id}/matches`, `.../approve`, `.../reject`, `.../undo`, `/reconciliations/open-items` |
| Financeiro | `/financial/summary`, `/financial/entries`, `/financial/entries/{id}/settle`, `/financial/settlements/suggest` |
| Fiscal e CBS | `/fiscal/documents`, `/fiscal/findings`, `/fiscal/reconciliations`, `/tax/records`, `/tax/cbs/summary`, `/tax/guides` |
| Integrações | `/integrations/providers`, `/integrations`, `/integrations/{id}/test`, `/integrations/{id}/sync`, `/integrations/{id}/logs` |
| Assistente | `/ai-agent/ask`, `/ai-agent/capabilities`, `/ai-agent/conversations` |
| Painel e relatórios | `/dashboard`, `/reports`, `/reports/{tipo}?format=json\|pdf\|xlsx` |
| Assinatura | `/billing/plans`, `/billing/tenants/{id}/subscription` (consulta, troca, cancelamento, retomada e cartão), `/billing/stripe/webhook`, `/billing/webhook` |

Em `GET /dashboard`, `reconciliation.bank_transactions`, `reconciled`, `pending` e `divergent_transactions` contam **transações bancárias distintas** pela data do lançamento no intervalo solicitado. `pending = bank_transactions - reconciled`; `divergent_transactions` está contido em `pending`. A taxa é calculada sobre o total do extrato e retorna `null` quando não há transações. Os campos `pending_review` e `divergent` continuam representando **itens de revisão** (pares ou agrupamentos) de todos os períodos da empresa, e não entram no gráfico mensal.

### Portal de desenvolvedores (sandbox)

Acesse `/app/developers/` pelo menu **API Playground** ou diretamente. O playground funciona no navegador, sem enviar requisições financeiras. Ele trabalha com dados fictícios de PIX, cartão e boleto em centavos inteiros, sinaliza divergências de MDR, valor e data, e oferece cenários 200/206/401/422, JSON, visão visual, simulação de webhook, auditoria de saldo e snippets reativos em quatro linguagens. Use Ctrl/Cmd + K para buscar endpoints e eventos.

Os endpoints demonstrativos `/v1/reconciliations/batches`, `/v1/reconciliations/{batch_id}/discrepancies`, `/v1/webhooks/simulate` e `/v1/accounts/balances/audit` **não são rotas implementadas do backend atual**. A resposta 206 é um cenário didático (não uma recomendação de contrato HTTP). Nenhuma chave de produção deve ser inserida no navegador. O transporte HTTP em `app/web/developers/transport.js` permanece inativo; para ligar ao backend, confirme os contratos reais, autorize a sessão/empresa no servidor e adapte as respostas por um proxy autenticado.

### Assinaturas com Stripe

1. No ambiente de teste da Stripe, cadastre preços recorrentes mensais em BRL. Use R$ 149 para `starter`, R$ 399 para `professional` e R$ 999 para `office`. O Enterprise é contratado sob consulta.
2. Configure o Portal do cliente para atualização do cartão e da assinatura. Adicione os três preços às opções de troca e selecione a cobrança imediata das diferenças de preço (`always_invoice`). O Concilia IA verifica os limites da organização antes de enviar o cliente à confirmação. Um upgrade só libera o plano superior após confirmar uma fatura paga com o novo preço.
3. Cadastre `POST /billing/stripe/webhook` no Workbench com os eventos `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid`, `charge.refunded` e `charge.dispute.created`. Em um teste local, use o encaminhamento da Stripe CLI.
4. Defina `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` e `STRIPE_PRICE_IDS` no ambiente do servidor. Use apenas valores do mesmo ambiente Stripe e configure `APP_BASE_URL` com a origem pública do aplicativo. Se a conta estiver habilitada para Pix, defina `STRIPE_PIX_ENABLED=true`. Aplique `alembic upgrade head`.
5. Em Configurações → Plano, teste com um proprietário da organização. Confirme o Checkout com cartão de teste, verifique o plano após a entrega do webhook, troque de plano e teste cancelamento e retomada. No Pix, confira que a sessão pendente preserva o acesso anterior e que a confirmação abre um mês de acesso. Teste a expiração, reembolso e as permissões de um administrador e de outro tenant. Repita a configuração no ambiente de produção após a validação em teste.

O Checkout define o valor com base no plano ativo e confere o preço correspondente na Stripe. A opção cartão usa renovação automática, conforme a elegibilidade da bandeira e do emissor. No Pix, a organização paga um mês por vez e pode contratar novamente após o período vigente. A confirmação do pagamento chega pelo webhook. O período de avaliação existente continua regido por `TRIAL_DAYS`. Com cobrança comercial, a API verifica a assinatura e os recursos do plano no servidor.

Referências. [Webhooks de assinaturas](https://docs.stripe.com/billing/subscriptions/webhooks), [fluxos do Portal do cliente](https://docs.stripe.com/customer-management/portal-deep-links) e [meios de pagamento aceitos no Brasil](https://support.stripe.com/questions/accepted-payment-methods-in-brazil).

---

## Testes e CI

Para executar a suíte Python:

```bash
python -m pytest
```

Só os unitários, sem banco:

```bash
python -m pytest -m "not integration"
```

Só os de integração:

```bash
python -m pytest tests/integration
```

- Os testes de integração usam um **PostgreSQL real** em banco separado: por padrão `<banco>_test`, criado automaticamente, ou o definido em `TEST_DATABASE_URL` e `TEST_MIGRATION_DATABASE_URL`. O nome precisa terminar em `_test`.
- O schema é recriado **somente pelas migrations** a cada execução e os testes rodam com o usuário restrito, então o Row-Level Security vale em toda a suíte.
- Cada teste roda numa transação desfeita ao final; os arquivos vão para um diretório temporário.
- Nenhum teste chama a OpenAI ou APIs externas: as integrações usam `httpx.MockTransport`.

### Matriz de operações HTTP e histórico

```bash
python -m pytest -p tests.http_audit --http-audit-output /tmp/http-audit.json
```

O inventário é derivado do OpenAPI e os testes registram método, rota parametrizada, status HTTP e identificadores dos casos, sem conteúdo de requisições ou identificadores reais. Confira o [histórico da auditoria](docs/testes/README.md). O portal de desenvolvedores é um simulador e não equivale às rotas reais da API.

### Testes da interface e do portal

Em um servidor **descartável local**, na porta 8011, com PostgreSQL próprio, migrations aplicadas e dados fictícios, execute com Node.js 18+:

```bash
node tests/browser/developers-engine.cjs
node tests/browser/identity.cjs
node tests/browser/dashboard-metrics.cjs
node tests/browser/ux.cjs
node tests/browser/audit.cjs
```

Os testes de navegador exigem Playwright e Chrome/Chromium. O roteiro ampliado cobre 11 fluxos de cadastro, documentos, conciliação, financeiro, fiscal, integrações, assistente, relatórios, equipe, planos e segurança; o motor sandbox possui 16 testes, a identidade visual cobre os dois perfis e as larguras de 320/375/768/1440 px, o teste do dashboard verifica as contagens reais antes e depois das aprovações, divergências históricas e responsividade, e o roteiro de regressão percorre os fluxos de documentos, conciliação e financeiro com 30 verificações de layout. Veja [auditoria de UX](docs/auditoria-ux.md) e [identidade visual](docs/identidade-visual.md) para configuração detalhada. Não use uma base de produção.

A [CI](.github/workflows/ci.yml) aplica as migrations num banco vazio, cria o usuário restrito, verifica com `alembic check` que modelos e migrations estão sincronizados, roda a suíte com RLS, audita as dependências com `pip-audit` e faz o build da imagem, conferindo que ela não roda como root.

---

## Implantação em produção

### Imagem Docker

```bash
docker build -t conciliai-api .
```

Aplique as migrations com o usuário dono:

```bash
docker run --rm --network host --env-file .env conciliai-api alembic upgrade head
```

Suba a API com o usuário restrito:

```bash
docker run -d --network host --env-file .env -v conciliai_storage:/data/storage conciliai-api
```

Suba o worker com a mesma imagem:

```bash
docker run -d --network host --env-file .env conciliai-api python -m app.worker
```

### Checklist

- `ENVIRONMENT=production`, `JWT_SECRET_KEY` e `CREDENTIALS_ENCRYPTION_KEY` definidos e guardados com segurança.
- `DATABASE_URL` com o usuário restrito e `MIGRATION_DATABASE_URL` com o dono.
- `APP_BASE_URL` com o domínio público em HTTPS, atrás de um proxy reverso (Caddy, Nginx ou o do provedor), com `FORWARDED_ALLOW_IPS` apontando para o IP do proxy.
- SMTP configurado para convites, redefinição de senha e alertas.
- `RATE_LIMIT_STORAGE_URI` com Redis se houver mais de um processo da API.
- Volume persistente para `/data/storage` e backups agendados (veja abaixo).
- Worker rodando como processo separado, ou `python -m app.worker --once` no cron.
- `BILLING_WEBHOOK_SECRET` definido se a cobrança estiver ligada ao provedor de pagamento.

---

## Backups

```bash
scripts/backup.sh /caminho/dos/backups
```

O script gera `database.dump` (pg_dump) e `storage.tar.gz` com `SHA256SUMS`, usando o usuário dono (`MIGRATION_DATABASE_URL` ou `BACKUP_DATABASE_URL`). Ele apaga os backups com mais de `BACKUP_RETENTION_DAYS` dias (30 por padrão) e cifra com `gpg` se `BACKUP_GPG_RECIPIENT` estiver definido.

A restauração substitui os dados atuais:

```bash
scripts/restore.sh /caminho/dos/backups/20261208T030000Z --confirm
```

---

## Documentação complementar

- [Identidade visual e portal de desenvolvedores](docs/identidade-visual.md): design system, integração, testes e limites do sandbox.
- [Auditoria UX](docs/auditoria-ux.md): fluxos operacionais e testes de navegador.
- [docs/PERMISSOES.md](docs/PERMISSOES.md): perfis, isolamento e auditoria.
- [docs/AUDITORIA_E_ROADMAP.md](docs/AUDITORIA_E_ROADMAP.md): histórico da auditoria técnica e da evolução do projeto.
- `requirements.in` lista as dependências diretas, `requirements.txt` é o lock gerado em ambiente limpo e `requirements-dev.txt` acrescenta as ferramentas de teste.

---

## Autor

Desenvolvido por **Juan Pedro Ribeiro Tristão**.
