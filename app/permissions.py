"""
Controle de acesso centralizado.

Regras:
- Um usuario acessa dados de uma organizacao (tenant) somente se
  possui vinculo (membership) com ela e a organizacao esta ativa.
- Owner e admin acessam todas as empresas da organizacao.
- Accountant e user acessam todas as empresas se `all_companies` for
  True; caso contrario, somente as empresas em `membership_companies`.
- User (consulta) so le dados; nao envia, processa nem aprova.
- Sem acesso, a resposta e 404 (nao revela que o recurso existe).
  Com acesso mas perfil insuficiente, a resposta e 403.

Toda verificacao de acesso deve passar por este modulo.
"""

import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import Select, exists, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Company,
    Membership,
    MembershipCompany,
    MembershipRole,
    Tenant,
    User,
)
from app.security import get_current_user
from app.services.billing import require_subscription
from app.tenant_context import set_tenant


Role = MembershipRole

ROLE_RANK = {
    Role.owner: 3,
    Role.admin: 2,
    Role.accountant: 1,
    Role.user: 0,
}

FULL_ACCESS_ROLES = (Role.owner.value, Role.admin.value)


def has_role(role: str, min_role: Role) -> bool:
    try:
        return ROLE_RANK[Role(role)] >= ROLE_RANK[min_role]
    except ValueError:
        return False


def company_visible_to_membership():
    """
    Condicao SQL: a empresa (Company) e visivel para o vinculo
    (Membership) presentes na mesma consulta.
    """

    return or_(
        Membership.role.in_(FULL_ACCESS_ROLES),
        Membership.all_companies.is_(True),
        exists().where(
            MembershipCompany.membership_id == Membership.id,
            MembershipCompany.company_id == Company.id,
        ),
    )


def accessible_companies(user_id: uuid.UUID) -> Select:
    """Consulta das empresas que o usuario pode ver, em organizacoes ativas."""

    return (
        select(Company)
        .join(Membership, Membership.tenant_id == Company.tenant_id)
        .join(Tenant, Tenant.id == Company.tenant_id)
        .where(
            Membership.user_id == user_id,
            Tenant.is_active.is_(True),
            company_visible_to_membership(),
        )
    )


@dataclass(frozen=True)
class CompanyAccess:
    company: Company
    membership: Membership
    user: User

    @property
    def company_id(self) -> uuid.UUID:
        return self.company.id

    @property
    def role(self) -> str:
        return self.membership.role


def get_company_access(
    company_id: uuid.UUID,
    user: User,
    db: Session,
    min_role: Role = Role.accountant,
    require_active_company: bool = True,
    feature: str | None = None,
) -> CompanyAccess:

    query = (
        select(Company, Membership)
        .join(Membership, Membership.tenant_id == Company.tenant_id)
        .join(Tenant, Tenant.id == Company.tenant_id)
        .where(
            Company.id == company_id,
            Membership.user_id == user.id,
            Tenant.is_active.is_(True),
            company_visible_to_membership(),
        )
    )

    if require_active_company:
        query = query.where(Company.is_active.is_(True))

    row = db.execute(query).first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Empresa não encontrada ou sem acesso.",
        )

    company, membership = row

    if not has_role(membership.role, min_role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seu perfil não permite esta operação.",
        )

    # A partir daqui o banco so enxerga dados desta organizacao.
    set_tenant(db, company.tenant_id)
    if feature:
        require_subscription(db, company.tenant_id, feature)

    return CompanyAccess(company=company, membership=membership, user=user)


def require_company_access(min_role: Role = Role.accountant, *, feature: str | None = None, check_payment: bool = True):
    """
    Dependencia FastAPI: valida o cabecalho X-Company-Id para o
    usuario autenticado e exige o perfil minimo informado.
    """

    def dependency(
        x_company_id: uuid.UUID = Header(..., alias="X-Company-Id"),
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> CompanyAccess:
        access = get_company_access(
            company_id=x_company_id,
            user=current_user,
            db=db,
            min_role=min_role,
            feature=feature,
        )
        if check_payment and not feature and min_role != Role.user:
            require_subscription(db, access.company.tenant_id)
        return access

    dependency.__name__ = f"require_company_access_{min_role.value}"
    return dependency


# Dependencias compartilhadas pelas rotas.
# company_member: operar (enviar, processar, conciliar, revisar).
# company_viewer: somente consultar (inclui o perfil "user").
company_member = require_company_access(Role.accountant)
company_viewer = require_company_access(Role.user)


def get_tenant_membership(
    tenant_id: uuid.UUID,
    user: User,
    db: Session,
    min_role: Role = Role.accountant,
) -> Membership:
    """Vinculo do usuario com uma organizacao ativa, com perfil minimo."""

    membership = db.scalar(
        select(Membership)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .where(
            Membership.tenant_id == tenant_id,
            Membership.user_id == user.id,
            Tenant.is_active.is_(True),
        )
    )

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organização não encontrada ou sem acesso.",
        )

    if not has_role(membership.role, min_role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seu perfil não permite esta operação.",
        )

    return membership
