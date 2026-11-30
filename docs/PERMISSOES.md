# Permissões e isolamento

Implementação única em [app/permissions.py](../app/permissions.py). Nenhuma rota deve verificar acesso por conta própria.

## Perfis

| Perfil | Empresas que acessa | Pode |
|---|---|---|
| `owner` | Todas da organização | Tudo, inclusive conceder ou retirar o perfil owner |
| `admin` | Todas da organização | Cadastrar, alterar e desativar empresas; gerenciar membros (exceto owners) |
| `accountant` | Todas (`all_companies = true`) **ou** só as liberadas em `membership_companies` | Enviar e processar documentos, consultar transações, executar e revisar conciliações |

O perfil é validado no banco (`ck_memberships_role`).

## Regras de acesso

- O usuário só enxerga uma organização se tem vínculo com ela e ela está ativa.
- Endpoints com `X-Company-Id` exigem empresa **ativa**. Os endpoints `/companies/{id}` também mostram empresas desativadas, para que possam ser consultadas.
- **Sem acesso → 404** (não revela que o recurso existe). **Acesso com perfil insuficiente → 403.**
- Listagens (`/companies/`, `/auth/me`) e verificações por `X-Company-Id` usam a mesma regra (`accessible_companies` / `get_company_access`).

## Matriz por endpoint

| Endpoint | Perfil mínimo | Escopo |
|---|---|---|
| `POST /auth/register`, `POST /auth/login` | público | — |
| `GET /auth/me` | autenticado | Só organizações e empresas acessíveis |
| `POST /companies/` | admin | Organização do `tenant_id` |
| `GET /companies/`, `GET /companies/{id}` | accountant | Empresas acessíveis |
| `PATCH /companies/{id}`, `PATCH /companies/{id}/deactivate` | admin | Empresas da organização |
| `GET /tenants/{id}/members` | admin | Organização |
| `PATCH /tenants/{id}/members/{membership_id}` | admin (owner para mexer em owners) | Organização; precisa restar pelo menos 1 owner |
| `/documents/*`, `/transactions/*`, `/reconciliations/*`, `/bank-accounts/*` | accountant | Empresa do `X-Company-Id` |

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
2. As tabelas `documents`, `transactions`, `reconciliations`, `reconciliation_matches`, `reconciliation_match_items`, `bank_accounts` e `document_processing_runs` têm `tenant_id`, preenchido automaticamente a partir de `app.tenant_id`, e a política `tenant_isolation`: só se lê e grava linha com `tenant_id = app.tenant_id`. Sem organização definida, nada aparece e nada é gravado.
3. Chaves estrangeiras compostas `(id, tenant_id)` impedem ligar registros de organizações diferentes — vale até para o usuário dono, que não passa pelo RLS.

Usuários de banco:

| Usuário | Uso | RLS |
|---|---|---|
| `conciliacao` (dono) | Migrations (`MIGRATION_DATABASE_URL`) | Não se aplica |
| `conciliacao_app` (membro de `conciliacao_app_role`) | Aplicação (`DATABASE_URL`) | Aplica; sem acesso a `alembic_version`; sem `UPDATE`/`DELETE` em `audit_logs` |

**Tabela nova com dados de organização:** usar `tenant_column()` em `app/models.py`, chave composta com a tabela pai e, na migration, `ENABLE ROW LEVEL SECURITY` + política `tenant_isolation`. O teste `test_every_tenant_table_has_rls` falha se isso for esquecido.

## Auditoria

- `app/audit.py` → `record_event(db, ...)` antes do `commit`: a operação e o registro são gravados juntos ou nenhum dos dois.
- `audit_logs` é somente inclusão: o usuário da aplicação não tem permissão de alterar/excluir e um gatilho bloqueia `UPDATE`/`DELETE` até para o dono.
- Eventos registrados: `tenant.registered`, `auth.login_succeeded`, `auth.login_failed`, `company.created/updated/deactivated`, `member.updated`, `document.uploaded/downloaded/processed/processing_failed`, `bank_account.created/updated/deactivated`, `reconciliation.executed/failed`, `match.approved/rejected`. Cada um guarda autor, organização, empresa, entidade, detalhes (alterações de/para), IP e user-agent.
- Consulta: `GET /tenants/{id}/audit-logs` (owner/admin), com filtros por empresa, ação, autor, entidade e período.
- A decisão humana também fica no próprio match: `reviewed_by`, `reviewed_at`, `review_note`.

## Ainda não implementado

- Convite, adição e remoção de membros (Fase 5). Hoje um novo membro só entra pelo banco.
- Perfil somente leitura (ex.: o cliente do escritório consultando a própria empresa). A hierarquia de perfis já comporta um novo nível.
- Política de retenção dos registros de auditoria (LGPD) e exportação.
