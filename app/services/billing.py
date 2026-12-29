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
    AuditLog,
    Company,
    Document,
    Integration,
    Membership,
    Plan,
    Subscription,
)
from app.services.stripe_billing import MANAGED_PROVIDERS, PIX_PROVIDER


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


INTEGRATION_FEATURES = {
    "receita_federal_cbs": "receita_federal_cbs",
    "open_finance": "open_finance",
    "nfe": "conciliacao_fiscal",
    "nfse_nacional": "conciliacao_fiscal",
}


def requires_payment() -> bool:
    settings = get_settings()
    return settings.billing_enforce_limits and bool(settings.stripe_secret_key or settings.is_production)


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def get_subscription(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> tuple[Subscription, Plan] | None:
    query = (
        select(Subscription, Plan)
        .join(Plan, Plan.id == Subscription.plan_id)
        .where(Subscription.tenant_id == tenant_id)
    )
    if lock:
        query = query.with_for_update(of=Subscription).execution_options(populate_existing=True)
    row = db.execute(query).first()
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
    # A retirada do arquivo não devolve a cota. UNION evita contar o mesmo envio duas vezes.
    uploads = select(Document.id).where(
        Document.tenant_id == tenant_id, Document.created_at >= since
    ).union(select(AuditLog.entity_id).where(
        AuditLog.tenant_id == tenant_id, AuditLog.created_at >= since,
        AuditLog.action == "document.uploaded", AuditLog.entity_id.is_not(None),
    )).subquery()
    return {
        "companies": db.scalar(
            select(func.count(Company.id)).where(
                Company.tenant_id == tenant_id, Company.is_active.is_(True)
            )
        ) or 0,
        "users": db.scalar(
            select(func.count(Membership.id)).where(Membership.tenant_id == tenant_id)
        ) or 0,
        "documents_per_month": db.scalar(select(func.count()).select_from(uploads)) or 0,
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
    if subscription.status == "trialing":
        return subscription.trial_ends_at is None or subscription.trial_ends_at <= now
    if subscription.provider == PIX_PROVIDER:
        return subscription.current_period_end is None or subscription.current_period_end <= now
    if requires_payment():
        if subscription.provider not in MANAGED_PROVIDERS and subscription.provider != "gateway":
            return True
        if subscription.current_period_end is None:
            return True
        if subscription.status == "active" and subscription.current_period_end <= now:
            return True
    if subscription.status == "past_due" and subscription.current_period_end and (
        subscription.current_period_end + timedelta(days=PAST_DUE_GRACE_DAYS) < now
    ):
        return True
    return False


def _require_active(found):
    if found is None or subscription_is_blocked(found[0]):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Assinatura inativa ou período de teste encerrado. Regularize o plano para continuar.",
        )
    return found[1]


def require_subscription(db: Session, tenant_id: uuid.UUID, feature: str | None = None) -> None:
    if not requires_payment():
        return
    plan = _require_active(get_subscription(db, tenant_id))
    if feature and not _offers_feature(plan, feature):
        raise HTTPException(status_code=403, detail="O recurso não está incluído no plano da organização.")


def _offers_feature(plan: Plan, feature: str) -> bool:
    features = plan.features or []
    return "todos" in features or feature in features


def feature_available(db: Session, tenant_id: uuid.UUID, feature: str | None) -> bool:
    if not requires_payment():
        return True
    found = get_subscription(db, tenant_id)
    return bool(found and not subscription_is_blocked(found[0]) and (not feature or _offers_feature(found[1], feature)))


def check_quota(db: Session, tenant_id: uuid.UUID, quota: str, adding: int = 1) -> None:
    """402 se a assinatura estiver bloqueada; 403 se o limite do plano estourar."""

    if not get_settings().billing_enforce_limits:
        return

    commercial = requires_payment()
    found = get_subscription(db, tenant_id, lock=commercial)
    if found is None and not commercial:
        return
    plan = _require_active(found)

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
