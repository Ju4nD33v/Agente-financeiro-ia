
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status
)
from fastapi.security import HTTPAuthorizationCredentials

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db

from app.config import get_settings
from app.models import (
    Tenant,
    User,
    Membership,
    MembershipCompany,
    Company,
    Invitation,
    PasswordResetToken,
    RefreshToken,
)

from app.permissions import accessible_companies
from app.rate_limit import limiter, login_limit, register_limit

from app.schemas import (
    TenantRegistrationIn,
    RegistrationOut,
    LoginIn,
    MeOut,
    TokenOut,
    ChangePasswordIn,
    InvitationAcceptIn,
    PasswordResetConfirmIn,
    PasswordResetRequestIn,
    RefreshIn,
    SessionOut,
)

from app.security import (
    hash_password,
    verify_password,
    get_current_user,
    bearer_scheme,
    hash_token,
    new_opaque_token,
)
from app.services import mailer, sessions
from app.services.legal import require_acceptance, record_acceptance
from app.services.billing import check_quota, requires_payment, start_trial
from app.services.sessions import issue_tokens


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

    legal = require_acceptance(data.accept_terms, data.terms_version)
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

        # Toda organizacao nova comeca no periodo de teste.
        start_trial(db, tenant.id)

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

        record_acceptance(db, user_id=user.id, tenant_id=tenant.id,
                          company_id=company.id if company else None, document=legal, source="registration")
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

    tokens, _ = issue_tokens(db, user, request)

    record_event(
        db,
        action="auth.login_succeeded",
        actor_user_id=user.id,
    )
    db.commit()

    return tokens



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


# ---------------------------------------------------------------- sessoes

@router.post("/refresh", response_model=TokenOut)
@limiter.limit(login_limit)
def refresh_session(request: Request, data: RefreshIn, db: Session = Depends(get_db)):
    """Troca o refresh token por um novo par (o anterior deixa de valer)."""
    tokens = sessions.rotate(db, data.refresh_token, request)
    db.commit()
    return tokens


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(data: RefreshIn, db: Session = Depends(get_db)):
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(data.refresh_token)))
    if token is not None and token.revoked_at is None:
        token.revoked_at = datetime.now(timezone.utc)
        record_event(db, action="auth.logout", actor_user_id=token.user_id,
                     entity_type="refresh_token", entity_id=token.id)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Encerra todas as sessoes, inclusive tokens de acesso ja emitidos."""
    revoked = sessions.revoke_all(db, current_user)
    record_event(db, action="auth.logout_all", actor_user_id=current_user.id, details={"sessions": revoked})
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == current_user.id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > datetime.now(timezone.utc),
        ).order_by(RefreshToken.created_at.desc())
    ).all()


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    token = db.scalar(select(RefreshToken).where(
        RefreshToken.id == session_id, RefreshToken.user_id == current_user.id,
    ))
    if token is None:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    if token.revoked_at is None:
        token.revoked_at = datetime.now(timezone.utc)
        record_event(db, action="auth.session_revoked", actor_user_id=current_user.id,
                     entity_type="refresh_token", entity_id=token.id)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- senha

@router.post("/change-password", response_model=TokenOut)
def change_password(
    request: Request,
    data: ChangePasswordIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(data.current_password, current_user.hashed_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Senha atual incorreta.")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=422, detail="A nova senha deve ser diferente da atual.")

    current_user.hashed_password = hash_password(data.new_password)
    sessions.revoke_all(db, current_user)
    tokens, _ = issue_tokens(db, current_user, request)
    record_event(db, action="auth.password_changed", actor_user_id=current_user.id)
    db.commit()
    return tokens


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(login_limit)
def request_password_reset(request: Request, data: PasswordResetRequestIn, db: Session = Depends(get_db)):
    """Sempre responde igual, exista ou nao a conta (nao revela e-mails)."""
    settings = get_settings()
    user = db.scalar(select(User).where(User.email == str(data.email).lower()))
    if user is not None and user.is_active:
        raw = new_opaque_token()
        db.add(PasswordResetToken(
            user_id=user.id, token_hash=hash_token(raw),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.password_reset_expire_minutes),
        ))
        record_event(db, action="auth.password_reset_requested", actor_user_id=user.id)
        db.commit()
        mailer.send_email(
            user.email, "Redefinição de senha",
            f"Olá, {user.full_name}.\n\nPara redefinir sua senha, acesse:\n"
            f"{settings.app_base_url}/app/#/redefinir-senha?token={raw}\n\n"
            f"O link vale por {settings.password_reset_expire_minutes} minutos. "
            "Se você não pediu a redefinição, ignore este e-mail.",
        )
    return {"message": "Se o e-mail estiver cadastrado, enviaremos as instruções."}


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(login_limit)
def confirm_password_reset(request: Request, data: PasswordResetConfirmIn, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    token = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(data.token)).with_for_update()
    )
    if token is None or token.used_at is not None or token.expires_at <= now:
        raise HTTPException(status_code=400, detail="Link de redefinição inválido ou expirado.")
    user = db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail="Link de redefinição inválido ou expirado.")

    token.used_at = now
    user.hashed_password = hash_password(data.new_password)
    sessions.revoke_all(db, user)
    record_event(db, action="auth.password_reset_completed", actor_user_id=user.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- convites

@router.post("/invitations/accept", response_model=TokenOut)
@limiter.limit(register_limit)
def accept_invitation(
    request: Request,
    data: InvitationAcceptIn,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    token_hash = hash_token(data.token)
    if requires_payment():
        tenant_id = db.scalar(select(Invitation.tenant_id).where(Invitation.token_hash == token_hash))
        if tenant_id is not None:
            db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update(key_share=True))
    invitation = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash).with_for_update())
    if invitation is None or invitation.accepted_at or invitation.revoked_at or invitation.expires_at <= now:
        raise HTTPException(status_code=400, detail="Convite inválido ou expirado.")
    tenant = db.get(Tenant, invitation.tenant_id)
    if tenant is None or not tenant.is_active:
        raise HTTPException(status_code=400, detail="Convite inválido ou expirado.")

    user = db.scalar(select(User).where(User.email == invitation.email))
    if user is not None:
        # Conta existente: precisa estar autenticada como o convidado.
        current = get_current_user(credentials, db)
        if current.id != user.id:
            raise HTTPException(status_code=403, detail="Entre com a conta do e-mail convidado.")
    else:
        if not data.full_name or not data.password:
            raise HTTPException(status_code=422, detail="Informe nome e senha para criar a conta.")

    legal = require_acceptance(data.accept_terms, data.terms_version)
    if user is None:
        user = User(full_name=data.full_name.strip(), email=invitation.email,
                    hashed_password=hash_password(data.password))
        db.add(user)
        db.flush()

    exists = db.scalar(select(Membership).where(
        Membership.tenant_id == invitation.tenant_id, Membership.user_id == user.id,
    ))
    if exists is not None:
        raise HTTPException(status_code=409, detail="Você já participa desta organização.")

    if requires_payment():
        check_quota(db, invitation.tenant_id, "users")
    membership = Membership(
        tenant_id=invitation.tenant_id, user_id=user.id, role=invitation.role,
        all_companies=invitation.all_companies,
    )
    db.add(membership)
    db.flush()
    if not invitation.all_companies:
        valid = set(db.scalars(select(Company.id).where(
            Company.tenant_id == invitation.tenant_id,
            Company.id.in_([uuid.UUID(c) for c in invitation.company_ids or []]),
        )))
        db.add_all(MembershipCompany(membership_id=membership.id, company_id=c) for c in valid)

    invitation.accepted_at = now
    record_event(db, action="invitation.accepted", actor_user_id=user.id, tenant_id=invitation.tenant_id,
                 entity_type="invitation", entity_id=invitation.id, details={"role": invitation.role})
    record_acceptance(db, user_id=user.id, tenant_id=invitation.tenant_id,
                      document=legal, source="invitation")
    tokens, _ = issue_tokens(db, user, request)
    db.commit()
    return tokens
