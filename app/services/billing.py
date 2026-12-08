"""
Planos, assinaturas e limites de uso.

Os limites ficam em plans.limits (None = ilimitado). A checagem usa a
assinatura da organizacao; organizacao sem assinatura (instalacao
antiga) nao e bloqueada. BILLING_ENFORCE_LIMITS=false desliga tudo.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AIUsageLog,
    Company,
    Document,
    Integration,
    Membership,
    Plan,
    Subscription,
)


BLOCKING_STATUSES = {"cancelled"}
# Inadimplente: tolerancia antes de bloquear novas operacoes.
PAST_DUE_GRACE_DAYS = 7

QUOTA_LABELS = {
    "companies": "empresas",
    "users": "usuários",
    "documents_per_month": "documentos no mês",
    "ai_requests_per_month": "consultas de IA no mês",
    "integrations": "integrações",
}


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def get_subscription(db: Session, tenant_id: uuid.UUID) -> tuple[Subscription, Plan] | None:
    row = db.execute(
        select(Subscription, Plan)
        .join(Plan, Plan.id == Subscription.plan_id)
        .where(Subscription.tenant_id == tenant_id)
    ).first()
    return (row[0], row[1]) if row else None


def start_trial(db: Session, tenant_id: uuid.UUID, plan_code: str = "professional") -> Subscription | None:
    plan = db.scalar(select(Plan).where(Plan.code == plan_code, Plan.is_active.is_(True)))
    if plan is None:
        return None
    now = datetime.now(timezone.utc)
    trial_end = now + timedelta(days=get_settings().trial_days)
    subscription = Subscription(
        tenant_id=tenant_id,
        plan_id=plan.id,
        status="trialing",
        trial_ends_at=trial_end,
        current_period_start=now,
        current_period_end=trial_end,
        cancel_at_period_end=False,
    )
    db.add(subscription)
    return subscription


def usage(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    """Consumo atual. Documentos e IA dependem do tenant na sessao (RLS)."""

    since = month_start()
    return {
        "companies": db.scalar(
            select(func.count(Company.id)).where(
                Company.tenant_id == tenant_id, Company.is_active.is_(True)
            )
        ) or 0,
        "users": db.scalar(
            select(func.count(Membership.id)).where(Membership.tenant_id == tenant_id)
        ) or 0,
        "documents_per_month": db.scalar(
            select(func.count(Document.id)).where(
                Document.tenant_id == tenant_id, Document.created_at >= since
            )
        ) or 0,
        "ai_requests_per_month": db.scalar(
            select(func.count(AIUsageLog.id)).where(
                AIUsageLog.tenant_id == tenant_id,
                AIUsageLog.created_at >= since,
                AIUsageLog.status == "succeeded",
            )
        ) or 0,
        "integrations": db.scalar(
            select(func.count(Integration.id)).where(
                Integration.tenant_id == tenant_id, Integration.status != "inactive"
            )
        ) or 0,
    }


def subscription_is_blocked(subscription: Subscription) -> bool:
    now = datetime.now(timezone.utc)
    if subscription.status in BLOCKING_STATUSES:
        return True
    if subscription.status == "trialing" and subscription.trial_ends_at and subscription.trial_ends_at < now:
        return True
    if subscription.status == "past_due" and subscription.current_period_end and (
        subscription.current_period_end + timedelta(days=PAST_DUE_GRACE_DAYS) < now
    ):
        return True
    return False


def check_quota(db: Session, tenant_id: uuid.UUID, quota: str, adding: int = 1) -> None:
    """402 se a assinatura estiver bloqueada; 403 se o limite do plano estourar."""

    if not get_settings().billing_enforce_limits:
        return

    found = get_subscription(db, tenant_id)
    if found is None:
        return

    subscription, plan = found

    if subscription_is_blocked(subscription):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Assinatura inativa ou período de teste encerrado. Regularize o plano para continuar.",
        )

    limit = (plan.limits or {}).get(quota)
    if limit is None:
        return

    current = usage(db, tenant_id)[quota]
    if current + adding > int(limit):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Limite do plano {plan.name} atingido: {limit} {QUOTA_LABELS.get(quota, quota)}. "
                "Faça upgrade do plano para continuar."
            ),
        )
