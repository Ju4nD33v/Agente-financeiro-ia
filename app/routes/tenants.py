import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit import changes, record_event
from app.database import get_db
from app.models import Company, Membership, MembershipCompany, User
from app.permissions import Role, get_tenant_membership
from app.schemas import MemberOut, MemberUpdateIn
from app.security import get_current_user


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
