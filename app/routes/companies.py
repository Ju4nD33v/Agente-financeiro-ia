import uuid

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status
)

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db

from app.models import (
    Company,
    Membership,
    Tenant,
    User
)

from app.schemas import (
    CompanyCreateIn,
    CompanyUpdateIn,
    CompanyOut
)

from app.security import get_current_user


router = APIRouter(
    prefix="/companies",
    tags=["Empresas"]
)


# Verifica se o usuario pertence a uma organizacao ativa.
def get_membership(
    tenant_id: uuid.UUID,
    current_user: User,
    db: Session
):

    membership = db.scalar(
        select(Membership)
        .join(
            Tenant,
            Tenant.id == Membership.tenant_id
        )
        .where(
            Membership.tenant_id == tenant_id,
            Membership.user_id == current_user.id,
            Tenant.is_active.is_(True)
        )
    )

    return membership


# Busca uma empresa que pertence a uma organizacao
# na qual o usuario possui vinculo.
def get_accessible_company(
    company_id: uuid.UUID,
    current_user: User,
    db: Session
):

    company = db.scalar(
        select(Company)
        .join(
            Membership,
            Membership.tenant_id == Company.tenant_id
        )
        .join(
            Tenant,
            Tenant.id == Company.tenant_id
        )
        .where(
            Company.id == company_id,
            Membership.user_id == current_user.id,
            Tenant.is_active.is_(True)
        )
    )

    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Empresa nao encontrada ou sem acesso."
        )

    return company


# Somente owner e admin podem gerenciar empresas.
def require_company_admin(
    membership: Membership
):

    if membership.role not in {"owner", "admin"}:

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seu perfil nao permite gerenciar empresas."
        )


# Cadastra uma empresa em uma organizacao autorizada.
@router.post(
    "/",
    response_model=CompanyOut,
    status_code=status.HTTP_201_CREATED
)
def create_company(
    data: CompanyCreateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    membership = get_membership(
        data.tenant_id,
        current_user,
        db
    )

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organizacao nao encontrada ou sem acesso."
        )

    require_company_admin(membership)

    company = Company(
        tenant_id=data.tenant_id,
        legal_name=data.legal_name,
        trade_name=data.trade_name,
        cnpj=data.cnpj
    )

    try:

        db.add(company)
        db.commit()
        db.refresh(company)

    except IntegrityError:

        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ja existe uma empresa com este CNPJ nesta organizacao."
        )

    return company


# Lista empresas das organizacoes do usuario.
@router.get(
    "/",
    response_model=list[CompanyOut]
)
def list_companies(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    companies = db.scalars(
        select(Company)
        .join(
            Membership,
            Membership.tenant_id == Company.tenant_id
        )
        .join(
            Tenant,
            Tenant.id == Company.tenant_id
        )
        .where(
            Membership.user_id == current_user.id,
            Tenant.is_active.is_(True)
        )
        .order_by(Company.created_at.desc())
    ).all()

    return companies


# Consulta uma empresa especifica.
@router.get(
    "/{company_id}",
    response_model=CompanyOut
)
def get_company(
    company_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    company = get_accessible_company(
        company_id,
        current_user,
        db
    )

    return company


# Atualiza os dados de uma empresa.
@router.patch(
    "/{company_id}",
    response_model=CompanyOut
)
def update_company(
    company_id: uuid.UUID,
    data: CompanyUpdateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    company = get_accessible_company(
        company_id,
        current_user,
        db
    )

    membership = get_membership(
        company.tenant_id,
        current_user,
        db
    )

    require_company_admin(membership)

    update_data = data.model_dump(
        exclude_unset=True
    )

    for field, value in update_data.items():
        setattr(company, field, value)

    try:

        db.commit()
        db.refresh(company)

    except IntegrityError:

        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ja existe uma empresa com este CNPJ nesta organizacao."
        )

    return company


# Desativa uma empresa sem excluir seus dados.
@router.patch(
    "/{company_id}/deactivate",
    response_model=CompanyOut
)
def deactivate_company(
    company_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    company = get_accessible_company(
        company_id,
        current_user,
        db
    )

    membership = get_membership(
        company.tenant_id,
        current_user,
        db
    )

    require_company_admin(membership)

    if not company.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esta empresa ja esta desativada."
        )

    company.is_active = False

    db.commit()
    db.refresh(company)

    return company