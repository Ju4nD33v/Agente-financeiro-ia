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
| `/documents/*`, `/transactions/*`, `/reconciliations/*` | accountant | Empresa do `X-Company-Id` |

## Como usar numa rota nova

```python
from app.permissions import CompanyAccess, Role, company_member, require_company_access

@router.get("/algo")
def algo(access: CompanyAccess = Depends(company_member)):
    ...  # access.company_id, access.user, access.role

company_admin = require_company_access(Role.admin)   # quando exigir admin
```

Toda consulta a dados da empresa deve filtrar por `access.company_id`. Os testes em `tests/integration/test_permissions.py` devem ganhar um caso para cada endpoint novo.

## Ainda não implementado

- Convite, adição e remoção de membros (Fase 5). Hoje um novo membro só entra pelo banco.
- Perfil somente leitura (ex.: o cliente do escritório consultando a própria empresa). A hierarquia de perfis já comporta um novo nível.
- Registro de auditoria das alterações de perfil e das decisões de conciliação (etapa 4).
- Isolamento reforçado no próprio banco (`tenant_id` nas tabelas de dados + Row-Level Security) (etapa 4).
