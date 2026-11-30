
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    status
)

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db

from app.models import (
    Tenant,
    User,
    Membership,
    Company
)

from app.permissions import accessible_companies
from app.rate_limit import limiter, login_limit, register_limit

from app.schemas import (
    TenantRegistrationIn,
    RegistrationOut,
    LoginIn,
    MeOut,
    TokenOut
)

from app.security import (
    hash_password,
    verify_password,
    create_access_token,
    get_current_user,
    ACCESS_TOKEN_EXPIRE_MINUTES
)


router = APIRouter(
    prefix="/auth",
    tags=["Autenticacao"]
)


@router.post(
    "/register",
    response_model=RegistrationOut,
    status_code=status.HTTP_201_CREATED
)
@limiter.limit(register_limit)
def register_tenant(
    request: Request,
    data: TenantRegistrationIn,
    db: Session = Depends(get_db)
):

    email = str(data.email).lower()


    existing_user = db.scalar(
        select(User).where(User.email == email)
    )

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Este email ja esta cadastrado."
        )

    tenant = Tenant(
        name=data.tenant_name.strip(),
        tenant_type=data.tenant_type
    )

    user = User(
        full_name=data.full_name.strip(),
        email=email,
        hashed_password=hash_password(data.password)
    )

    try:

        db.add(tenant)
        db.add(user)

        db.flush()

        membership = Membership(
            tenant_id=tenant.id,
            user_id=user.id,
            role="owner"
        )

        db.add(membership)

        company = None

        if data.tenant_type == "direct_company":

            company = Company(
                tenant_id=tenant.id,
                legal_name=data.company_legal_name.strip(),
                cnpj=data.company_cnpj
            )

            db.add(company)

        db.flush()

        record_event(
            db,
            action="tenant.registered",
            actor_user_id=user.id,
            tenant_id=tenant.id,
            company_id=company.id if company else None,
            entity_type="tenant",
            entity_id=tenant.id,
            details={"tenant_type": tenant.tenant_type},
        )

        db.commit()


        db.refresh(user)
        db.refresh(tenant)

    except IntegrityError:

        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Email ou CNPJ ja cadastrado nesta organizacao."
        )

    except Exception:

        db.rollback()
        raise

    # O id da empresa so existe depois do flush/commit.
    company_data = None

    if company is not None:
        company_data = {
            "id": str(company.id),
            "legal_name": company.legal_name,
            "cnpj": company.cnpj
        }

    return {
        "user": {
            "id": str(user.id),
            "full_name": user.full_name,
            "email": user.email
        },
        "tenant": {
            "id": str(tenant.id),
            "name": tenant.name,
            "tenant_type": tenant.tenant_type
        },
        "company": company_data
    }


@router.post(
    "/login",
    response_model=TokenOut
)
@limiter.limit(login_limit)
def login(
    request: Request,
    data: LoginIn,
    db: Session = Depends(get_db)
):


    user = db.scalar(
        select(User).where(User.email == str(data.email).lower())
    )


    email = str(data.email).lower()

    if user is None or not verify_password(
        data.password,
        user.hashed_password
    ):

        record_event(
            db,
            action="auth.login_failed",
            actor_user_id=user.id if user else None,
            details={"email": email, "reason": "invalid_credentials"},
        )
        db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou senha incorretos.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if not user.is_active:

        record_event(
            db,
            action="auth.login_failed",
            actor_user_id=user.id,
            details={"email": email, "reason": "inactive_user"},
        )
        db.commit()

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta conta esta desativada."
        )

    record_event(
        db,
        action="auth.login_succeeded",
        actor_user_id=user.id,
    )
    db.commit()

    access_token = create_access_token(user.id)

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60
    }



@router.get(
    "/me",
    response_model=MeOut
)
def read_current_user(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    # Organizacoes ativas das quais o usuario participa.
    rows = db.execute(
        select(Membership, Tenant)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .where(
            Membership.user_id == current_user.id,
            Tenant.is_active.is_(True)
        )
        .order_by(Tenant.name.asc())
    ).all()

    tenant_ids = [tenant.id for _, tenant in rows]

    companies_by_tenant = {tenant_id: [] for tenant_id in tenant_ids}

    if tenant_ids:
        # Respeita o acesso restrito por empresa.
        companies = db.scalars(
            accessible_companies(current_user.id)
            .order_by(Company.legal_name.asc())
        ).all()

        for company in companies:
            companies_by_tenant[company.tenant_id].append(company)

    return {
        "id": current_user.id,
        "full_name": current_user.full_name,
        "email": current_user.email,
        "is_active": current_user.is_active,
        "memberships": [
            {
                "tenant_id": tenant.id,
                "tenant_name": tenant.name,
                "tenant_type": tenant.tenant_type,
                "role": membership.role,
                "companies": companies_by_tenant[tenant.id]
            }
            for membership, tenant in rows
        ]
    }
