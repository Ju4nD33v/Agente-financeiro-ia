import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.audit import changes, record_event
from app.config import get_settings
from app.database import get_db
from app.models import Company, Invitation, Membership, MembershipCompany, Tenant, User
from app.permissions import Role, get_tenant_membership
from app.schemas import InvitationIn, InvitationOut, MemberOut, MemberUpdateIn
from app.security import get_current_user, hash_token, new_opaque_token
from app.services import mailer
from app.services.billing import check_quota, requires_payment


router = APIRouter(
    prefix="/tenants",
    tags=["Organizacoes"],
)


def _member_rows(db: Session, tenant_id: uuid.UUID, membership_id=None):
    query = (
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == tenant_id)
        .order_by(Membership.created_at.asc())
    )

    if membership_id is not None:
        query = query.where(Membership.id == membership_id)

    rows = db.execute(query).all()

    membership_ids = [membership.id for membership, _ in rows]
    companies = defaultdict(list)

    if membership_ids:
        for link in db.scalars(
            select(MembershipCompany).where(
                MembershipCompany.membership_id.in_(membership_ids)
            )
        ):
            companies[link.membership_id].append(link.company_id)

    return [
        {
            "membership_id": membership.id,
            "user_id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "role": membership.role,
            "all_companies": membership.all_companies,
            "company_ids": sorted(companies[membership.id], key=str),
            "created_at": membership.created_at,
        }
        for membership, user in rows
    ]


def _access_snapshot(db: Session, membership: Membership) -> dict:
    company_ids = db.scalars(
        select(MembershipCompany.company_id).where(
            MembershipCompany.membership_id == membership.id
        )
    ).all()

    return {
        "role": membership.role,
        "all_companies": membership.all_companies,
        "company_ids": sorted(str(item) for item in company_ids),
    }


@router.get(
    "/{tenant_id}/members",
    response_model=list[MemberOut],
)
def list_members(
    tenant_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Somente owner e admin veem a equipe.
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)

    return _member_rows(db, tenant_id)


@router.patch(
    "/{tenant_id}/members/{membership_id}",
    response_model=MemberOut,
)
def update_member(
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    data: MemberUpdateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor = get_tenant_membership(
        tenant_id, current_user, db, min_role=Role.admin
    )

    target = db.scalar(
        select(Membership)
        .where(
            Membership.id == membership_id,
            Membership.tenant_id == tenant_id,
        )
        .with_for_update()
    )

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membro não encontrado.",
        )

    actor_is_owner = actor.role == Role.owner.value

    before = _access_snapshot(db, target)

    # Admin nao altera owners nem promove alguem a owner.
    if not actor_is_owner and (
        target.role == Role.owner.value or data.role == Role.owner.value
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Somente um owner pode alterar ou conceder o perfil owner.",
        )

    if data.role is not None and data.role != target.role:

        if target.role == Role.owner.value:
            # Bloqueia os owners para evitar duas remocoes simultaneas.
            owners = db.scalars(
                select(Membership.id)
                .where(
                    Membership.tenant_id == tenant_id,
                    Membership.role == Role.owner.value,
                )
                .with_for_update()
            ).all()

            if len(owners) <= 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A organização precisa manter pelo menos um owner.",
                )

        target.role = data.role

    if data.all_companies is not None:
        target.all_companies = data.all_companies

    if data.company_ids is not None:
        company_ids = set(data.company_ids)

        if company_ids:
            found = db.scalar(
                select(func.count(Company.id)).where(
                    Company.id.in_(company_ids),
                    Company.tenant_id == tenant_id,
                )
            )

            if found != len(company_ids):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Uma ou mais empresas não pertencem a esta organização.",
                )

        db.execute(
            delete(MembershipCompany).where(
                MembershipCompany.membership_id == target.id
            )
        )

        db.add_all(
            MembershipCompany(membership_id=target.id, company_id=company_id)
            for company_id in company_ids
        )

    db.flush()

    after = _access_snapshot(db, target)

    record_event(
        db,
        action="member.updated",
        actor_user_id=current_user.id,
        tenant_id=tenant_id,
        entity_type="membership",
        entity_id=target.id,
        details={
            "user_id": target.user_id,
            "changes": changes(before, after),
        },
    )

    db.commit()

    return _member_rows(db, tenant_id, membership_id=target.id)[0]


# ---------------------------------------------------------------- membros

@router.delete(
    "/{tenant_id}/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_member(
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    target = db.scalar(
        select(Membership).where(Membership.id == membership_id, Membership.tenant_id == tenant_id)
        .with_for_update()
    )
    leaving = target is not None and target.user_id == current_user.id
    # Qualquer membro pode sair; remover outros exige admin.
    actor = get_tenant_membership(
        tenant_id, current_user, db, min_role=Role.user if leaving else Role.admin
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membro não encontrado.")

    if target.role == Role.owner.value:
        if actor.role != Role.owner.value:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="Somente um owner pode remover outro owner.")
        owners = db.scalars(
            select(Membership.id).where(
                Membership.tenant_id == tenant_id, Membership.role == Role.owner.value,
            ).with_for_update()
        ).all()
        if len(owners) <= 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="A organização precisa manter pelo menos um owner.")

    snapshot = _access_snapshot(db, target)
    db.execute(delete(MembershipCompany).where(MembershipCompany.membership_id == target.id))
    db.delete(target)
    record_event(
        db, action="member.removed", actor_user_id=current_user.id, tenant_id=tenant_id,
        entity_type="membership", entity_id=target.id,
        details={"user_id": target.user_id, "self": leaving, **snapshot},
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- convites

def _invitation_out(invitation: Invitation, accept_url: str | None = None) -> dict:
    return {
        "id": invitation.id, "tenant_id": invitation.tenant_id, "email": invitation.email,
        "role": invitation.role, "all_companies": invitation.all_companies,
        "company_ids": invitation.company_ids or [], "expires_at": invitation.expires_at,
        "accepted_at": invitation.accepted_at, "revoked_at": invitation.revoked_at,
        "created_at": invitation.created_at, "accept_url": accept_url,
    }


def _pending_invitations(db, tenant_id) -> int:
    return db.scalar(
        select(func.count(Invitation.id)).where(
            Invitation.tenant_id == tenant_id, Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None), Invitation.expires_at > datetime.now(timezone.utc),
        )
    ) or 0


@router.post(
    "/{tenant_id}/invitations",
    response_model=InvitationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    tenant_id: uuid.UUID,
    data: InvitationIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    actor = get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)
    if data.role == Role.owner.value and actor.role != Role.owner.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Somente um owner pode convidar outro owner.")

    already = db.scalar(
        select(Membership.id).join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == tenant_id, User.email == data.email)
    )
    if already:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este e-mail já participa da organização.")

    company_ids = sorted({str(c) for c in data.company_ids})
    if not data.all_companies:
        if not company_ids:
            raise HTTPException(status_code=422, detail="Informe as empresas liberadas.")
        found = db.scalar(select(func.count(Company.id)).where(
            Company.id.in_(data.company_ids), Company.tenant_id == tenant_id,
        ))
        if found != len(company_ids):
            raise HTTPException(status_code=422, detail="Uma ou mais empresas não pertencem a esta organização.")

    if requires_payment():
        db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update(key_share=True))

    # Um convite pendente por e-mail: o novo substitui o anterior.
    now = datetime.now(timezone.utc)
    db.execute(
        update(Invitation).where(
            Invitation.tenant_id == tenant_id, Invitation.email == data.email,
            Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None),
        ).values(revoked_at=now)
    )
    check_quota(db, tenant_id, "users", adding=1 + _pending_invitations(db, tenant_id))

    settings = get_settings()
    raw = new_opaque_token()
    invitation = Invitation(
        tenant_id=tenant_id, email=data.email, role=data.role, all_companies=data.all_companies,
        company_ids=company_ids if not data.all_companies else None, token_hash=hash_token(raw),
        invited_by=current_user.id,
        expires_at=now + timedelta(days=settings.invitation_expire_days),
    )
    db.add(invitation)
    db.flush()
    record_event(
        db, action="invitation.created", actor_user_id=current_user.id, tenant_id=tenant_id,
        entity_type="invitation", entity_id=invitation.id, details={"email": data.email, "role": data.role},
    )
    db.commit()
    db.refresh(invitation)

    tenant = db.get(Tenant, tenant_id)
    url = f"{settings.app_base_url}/app/#/convite?token={raw}"
    sent = mailer.send_email(
        data.email, f"Convite para {tenant.name}",
        f"{current_user.full_name} convidou você para participar de {tenant.name} "
        f"no sistema de conciliação.\n\nAceite o convite em:\n{url}\n\n"
        f"O convite vale por {settings.invitation_expire_days} dia(s).",
    )
    return _invitation_out(invitation, accept_url=None if sent and mailer.is_configured() else url)


@router.get("/{tenant_id}/invitations", response_model=list[InvitationOut])
def list_invitations(
    tenant_id: uuid.UUID,
    include_closed: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)
    query = select(Invitation).where(Invitation.tenant_id == tenant_id)
    if not include_closed:
        query = query.where(Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))
    return [_invitation_out(i) for i in db.scalars(query.order_by(Invitation.created_at.desc()))]


@router.post("/{tenant_id}/invitations/{invitation_id}/revoke", response_model=InvitationOut)
def revoke_invitation(
    tenant_id: uuid.UUID,
    invitation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)
    invitation = db.scalar(
        select(Invitation).where(Invitation.id == invitation_id, Invitation.tenant_id == tenant_id)
        .with_for_update()
    )
    if invitation is None:
        raise HTTPException(status_code=404, detail="Convite não encontrado.")
    if invitation.accepted_at or invitation.revoked_at:
        raise HTTPException(status_code=409, detail="O convite não está pendente.")
    invitation.revoked_at = datetime.now(timezone.utc)
    record_event(db, action="invitation.revoked", actor_user_id=current_user.id, tenant_id=tenant_id,
                 entity_type="invitation", entity_id=invitation.id)
    db.commit()
    db.refresh(invitation)
    return _invitation_out(invitation)
