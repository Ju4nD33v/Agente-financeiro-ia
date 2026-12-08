# Permissões e isolamento

Implementação única em [app/permissions.py](../app/permissions.py). Nenhuma rota deve verificar acesso por conta própria.

## Perfis

| Perfil | Empresas que acessa | Pode |
|---|---|---|
| `owner` | Todas da organização | Tudo, inclusive conceder ou retirar o perfil owner |
| `admin` | Todas da organização | Cadastrar, alterar e desativar empresas; gerenciar membros (exceto owners) |
| `accountant` | Todas (`all_companies = true`) **ou** só as liberadas em `membership_companies` | Enviar e processar documentos, conciliar e revisar, lançar contas, executar conciliação fiscal, testar e sincronizar integrações, gerar guias |
| `user` | Como o accountant (todas ou só as liberadas) | **Somente consulta**: listas, detalhes, painel, relatórios e assistente (ex.: o cliente do escritório vendo a própria empresa) |

O perfil é validado no banco (`ck_memberships_role`).

## Regras de acesso

- O usuário só enxerga uma organização se tem vínculo com ela e ela está ativa.
- Endpoints com `X-Company-Id` exigem empresa **ativa**. Os endpoints `/companies/{id}` também mostram empresas desativadas, para que possam ser consultadas.
- **Sem acesso → 404** (não revela que o recurso existe). **Acesso com perfil insuficiente → 403.**
- Listagens (`/companies/`, `/auth/me`) e verificações por `X-Company-Id` usam a mesma regra (`accessible_companies` / `get_company_access`).

## Matriz por endpoint

| Endpoint | Perfil mínimo | Escopo |
|---|---|---|
| `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/password-reset/*` | público (com rate limit) | — |
| `POST /auth/invitations/accept` | público com token do convite; conta existente precisa estar autenticada com o e-mail convidado | Organização do convite |
| `GET /auth/me`, `/auth/sessions`, `DELETE /auth/sessions/{id}`, `POST /auth/logout-all`, `/auth/change-password` | autenticado | Próprio usuário |
| `POST /companies/` | admin (+ limite de empresas do plano) | Organização do `tenant_id` |
| `GET /companies/`, `GET /companies/{id}` | accountant | Empresas acessíveis |
| `PATCH /companies/{id}`, `PATCH /companies/{id}/deactivate` | admin | Empresas da organização |
| `GET /tenants/{id}/members`, convites (`/tenants/{id}/invitations*`) | admin (owner para convidar owner) | Organização (+ limite de usuários) |
| `PATCH /tenants/{id}/members/{membership_id}` | admin (owner para mexer em owners) | Organização; precisa restar pelo menos 1 owner |
| `DELETE /tenants/{id}/members/{membership_id}` | admin; qualquer membro pode sair | Organização; precisa restar pelo menos 1 owner |
| `GET /tenants/{id}/audit-logs` | admin | Organização |
| `GET` em `/documents`, `/transactions`, `/reconciliations`, `/bank-accounts`, `/financial`, `/fiscal`, `/tax`, `/integrations`, `/dashboard`, `/reports`; `POST /ai-agent/ask` | user | Empresa do `X-Company-Id` |
| Escrita em `/documents`, `/reconciliations`, `/bank-accounts`, `/financial`, `/fiscal`; `POST /tax/guides`; `POST /integrations/{id}/test` e `/sync` | accountant | Empresa do `X-Company-Id` |
| `POST /integrations`, `PATCH /integrations/{id}`, `/deactivate` (credenciais) | admin | Empresa do `X-Company-Id` |
| `GET /billing/plans` | público | — |
| `GET /billing/tenants/{id}/subscription` | admin | Organização |
| `POST /billing/tenants/{id}/subscription/change-plan`, `/cancel`, `/resume` | owner | Organização |
| `POST /billing/webhook` | assinatura HMAC (`X-Billing-Signature`) | — |

Limites do plano: assinatura bloqueada (teste expirado, cancelada ou inadimplente há mais de 7 dias) → **402** em novas operações (upload, integrações, IA); limite do plano atingido → **403**. Consultas continuam liberadas.

## Como usar numa rota nova

```python
from app.permissions import CompanyAccess, Role, company_member, require_company_access

@router.get("/algo")
def algo(access: CompanyAccess = Depends(company_member)):
    ...  # access.company_id, access.user, access.role

company_admin = require_company_access(Role.admin)   # quando exigir admin
```

Toda consulta a dados da empresa deve filtrar por `access.company_id`. Os testes em `tests/integration/test_permissions.py` devem ganhar um caso para cada endpoint novo.

## Isolamento no banco (Row-Level Security)

Segunda camada, independente dos filtros das rotas:

1. `get_company_access` grava a organização validada em `app.tenant_id` (variável do PostgreSQL local à transação) — [app/tenant_context.py](../app/tenant_context.py). Depois de cada commit, um hook reaplica o valor na transação seguinte da mesma requisição.
2. As tabelas `documents`, `transactions`, `reconciliations`, `reconciliation_matches`, `reconciliation_match_items`, `bank_accounts`, `document_processing_runs`, `fiscal_documents`, `counterparties`, `financial_entries`, `financial_settlements`, `integrations`, `integration_logs`, `tax_records`, `fiscal_reconciliation_runs`, `fiscal_findings`, `agent_messages` e `ai_usage_logs` têm `tenant_id`, preenchido automaticamente a partir de `app.tenant_id`, e a política `tenant_isolation`: só se lê e grava linha com `tenant_id = app.tenant_id`. Sem organização definida, nada aparece e nada é gravado.
3. Chaves estrangeiras compostas `(id, tenant_id)` impedem ligar registros de organizações diferentes — vale até para o usuário dono, que não passa pelo RLS.

Usuários de banco:

| Usuário | Uso | RLS |
|---|---|---|
| `conciliacao` (dono) | Migrations (`MIGRATION_DATABASE_URL`) | Não se aplica |
| `conciliacao_app` (membro de `conciliacao_app_role`) | Aplicação e worker (`DATABASE_URL`) | Aplica; sem acesso a `alembic_version`; sem `UPDATE`/`DELETE` em `audit_logs`, `integration_logs` e `ai_usage_logs` |

**Tabela nova com dados de organização:** usar `tenant_column()` em `app/models.py`, chave composta com a tabela pai e, na migration, `ENABLE ROW LEVEL SECURITY` + política `tenant_isolation`. O teste `test_every_tenant_table_has_rls` falha se isso for esquecido.

## Auditoria

- `app/audit.py` → `record_event(db, ...)` antes do `commit`: a operação e o registro são gravados juntos ou nenhum dos dois.
- `audit_logs` é somente inclusão: o usuário da aplicação não tem permissão de alterar/excluir e um gatilho bloqueia `UPDATE`/`DELETE` até para o dono.
- Eventos registrados: cadastro, login (sucesso e falha), refresh com reuso detectado, logout, troca e redefinição de senha; empresas, membros (alteração e remoção) e convites; documentos (envio, download, processamento, conferência); contas bancárias; conciliações e decisões (aprovar, rejeitar, desfazer, manual); contas a pagar/receber e baixas; integrações (cadastro, alteração, teste, sincronização, desativação — só os **nomes** dos campos de credencial); guias de CBS; conciliação fiscal e decisões sobre pendências; exportação de relatórios; assinatura (troca de plano, cancelamento, webhooks). Cada um guarda autor, organização, empresa, entidade, detalhes, IP e user-agent.
- `integration_logs`: cada chamada a API externa (operação, método, endpoint **sem query string**, status, duração). Nunca corpo, token ou CPF/CNPJ da URL.
- `ai_usage_logs`: cada uso de IA (recurso, modelo, tokens, sucesso/falha), base dos limites do plano.
- Consulta: `GET /tenants/{id}/audit-logs` (owner/admin), com filtros por empresa, ação, autor, entidade e período.
- A decisão humana também fica no próprio match: `reviewed_by`, `reviewed_at`, `review_note`.

## Sessões e credenciais

- Access token JWT curto (`ACCESS_TOKEN_EXPIRE_MINUTES`) com `ver` = `users.token_version`. "Sair de todas as sessões", troca e redefinição de senha incrementam a versão: tokens já emitidos deixam de valer na hora.
- Refresh token opaco (só o hash SHA-256 fica no banco), rotacionado a cada uso. Reapresentar um token já trocado revoga todas as sessões do usuário (indício de roubo).
- Links de redefinição de senha e de convite: token opaco, uso único, com validade; a resposta de "esqueci a senha" é igual exista ou não a conta.
- Credenciais de integrações: cifradas com Fernet (`CREDENTIALS_ENCRYPTION_KEY`, obrigatória em produção), devolvidas mascaradas; desativar a integração apaga as credenciais. Certificado A1 só existe descriptografado em arquivo temporário durante a chamada mTLS.

## Ainda não implementado

- Política de retenção dos registros de auditoria (LGPD) e exportação dos dados do titular.
- Autenticação em dois fatores.
