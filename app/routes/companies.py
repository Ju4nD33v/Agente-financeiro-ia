import uuid

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.billing import check_quota
from app.audit import changes, record_event
from app.database import get_db

from app.models import Company, User
from app.permissions import (
    Role,
    accessible_companies,
    get_company_access,
    get_tenant_membership,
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

    # Somente owner e admin cadastram empresas.
    get_tenant_membership(
        data.tenant_id,
        current_user,
        db,
        min_role=Role.admin
    )

    check_quota(db, data.tenant_id, "companies")

    company = Company(
        tenant_id=data.tenant_id,
        legal_name=data.legal_name,
        trade_name=data.trade_name,
        cnpj=data.cnpj
    )

    try:

        db.add(company)
        db.flush()

        record_event(
            db,
            action="company.created",
            actor_user_id=current_user.id,
            tenant_id=company.tenant_id,
            company_id=company.id,
            entity_type="company",
            entity_id=company.id,
            details={"legal_name": company.legal_name, "cnpj": company.cnpj},
        )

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
        accessible_companies(current_user.id)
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

    access = get_company_access(
        company_id,
        current_user,
        db,
        require_active_company=False
    )

    return access.company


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

    # Somente owner e admin alteram empresas.
    company = get_company_access(
        company_id,
        current_user,
        db,
        min_role=Role.admin,
        require_active_company=False
    ).company

    update_data = data.model_dump(
        exclude_unset=True
    )

    before = {field: getattr(company, field) for field in update_data}

    for field, value in update_data.items():
        setattr(company, field, value)

    try:

        db.flush()

        record_event(
            db,
            action="company.updated",
            actor_user_id=current_user.id,
            tenant_id=company.tenant_id,
            company_id=company.id,
            entity_type="company",
            entity_id=company.id,
            details={"changes": changes(before, update_data)},
        )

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

    # Somente owner e admin alteram empresas.
    company = get_company_access(
        company_id,
        current_user,
        db,
        min_role=Role.admin,
        require_active_company=False
    ).company

    if not company.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esta empresa ja esta desativada."
        )

    company.is_active = False

    record_event(
        db,
        action="company.deactivated",
        actor_user_id=current_user.id,
        tenant_id=company.tenant_id,
        company_id=company.id,
        entity_type="company",
        entity_id=company.id,
    )

    db.commit()
    db.refresh(company)

    return company