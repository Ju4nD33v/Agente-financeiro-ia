import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuditLog, User
from app.permissions import Role, get_tenant_membership
from app.schemas import AuditLogOut
from app.security import get_current_user


router = APIRouter(
    prefix="/tenants",
    tags=["Auditoria"],
)


@router.get(
    "/{tenant_id}/audit-logs",
    response_model=list[AuditLogOut],
)
def list_audit_logs(
    tenant_id: uuid.UUID,
    company_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=100),
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = Query(default=None, max_length=50),
    entity_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Somente owner e admin consultam a auditoria da organizacao.
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)

    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=422,
            detail="A data inicial não pode ser posterior à data final.",
        )

    query = select(AuditLog).where(AuditLog.tenant_id == tenant_id)

    if company_id:
        query = query.where(AuditLog.company_id == company_id)

    if action:
        query = query.where(AuditLog.action == action)

    if actor_user_id:
        query = query.where(AuditLog.actor_user_id == actor_user_id)

    if entity_type:
        query = query.where(AuditLog.entity_type == entity_type)

    if entity_id:
        query = query.where(AuditLog.entity_id == entity_id)

    if date_from:
        query = query.where(
            AuditLog.created_at
            >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        )

    if date_to:
        query = query.where(
            AuditLog.created_at
            < datetime.combine(
                date_to + timedelta(days=1), time.min, tzinfo=timezone.utc
            )
        )

    return db.scalars(
        query
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
