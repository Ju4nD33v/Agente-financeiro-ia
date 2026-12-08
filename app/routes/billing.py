"""Planos, assinatura, consumo e webhook do gateway de pagamento (comercializacao)."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.database import get_db
from app.models import BillingEvent, Plan, Subscription, User
from app.permissions import Role, get_tenant_membership
from app.security import get_current_user
from app.services import billing


router = APIRouter(prefix="/billing", tags=["Assinatura"])

WEBHOOK_TOLERANCE_SECONDS = 300
PROVIDER = "gateway"
# Limites que precisam caber no plano novo ao mudar de plano.
STRUCTURAL_QUOTAS = ("companies", "users", "integrations")


class ChangePlanIn(BaseModel):
    plan_code: str = Field(min_length=2, max_length=30)


def _plan_out(plan: Plan) -> dict:
    return {
        "code": plan.code, "name": plan.name, "price_cents": plan.price_cents,
        "limits": plan.limits, "features": plan.features,
    }


def _subscription_out(db: Session, tenant_id: uuid.UUID) -> dict:
    found = billing.get_subscription(db, tenant_id)
    usage = billing.usage(db, tenant_id)
    if found is None:
        return {"subscription": None, "plan": None, "usage": usage, "blocked": False}
    subscription, plan = found
    limits = plan.limits or {}
    return {
        "subscription": {
            "status": subscription.status,
            "trial_ends_at": subscription.trial_ends_at,
            "current_period_start": subscription.current_period_start,
            "current_period_end": subscription.current_period_end,
            "cancel_at_period_end": subscription.cancel_at_period_end,
        },
        "plan": _plan_out(plan),
        "usage": {
            key: {"used": value, "limit": limits.get(key), "label": billing.QUOTA_LABELS.get(key, key)}
            for key, value in usage.items()
        },
        "blocked": billing.subscription_is_blocked(subscription),
    }


@router.get("/plans")
def list_plans(db: Session = Depends(get_db)):
    plans = db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.price_cents)).all()
    # Plano sob consulta (preco 0) por ultimo.
    return [_plan_out(p) for p in sorted(plans, key=lambda p: (p.price_cents == 0, p.price_cents))]


@router.get("/tenants/{tenant_id}/subscription")
def get_subscription(
    tenant_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.admin)
    return _subscription_out(db, tenant_id)


def _locked_subscription(db, tenant_id) -> Subscription:
    subscription = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id).with_for_update())
    if subscription is None:
        raise HTTPException(status_code=404, detail="Organização sem assinatura.")
    return subscription


@router.post("/tenants/{tenant_id}/subscription/change-plan")
def change_plan(
    tenant_id: uuid.UUID,
    data: ChangePlanIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.owner)
    plan = db.scalar(select(Plan).where(Plan.code == data.plan_code, Plan.is_active.is_(True)))
    if plan is None:
        raise HTTPException(status_code=404, detail="Plano não encontrado.")
    subscription = _locked_subscription(db, tenant_id)
    if subscription.status == "cancelled":
        raise HTTPException(status_code=409, detail="Assinatura cancelada. Contrate um novo plano pelo suporte.")
    if subscription.plan_id == plan.id:
        raise HTTPException(status_code=409, detail="A organização já está neste plano.")

    usage = billing.usage(db, tenant_id)
    exceeded = [
        billing.QUOTA_LABELS[key] for key in STRUCTURAL_QUOTAS
        if (plan.limits or {}).get(key) is not None and usage[key] > int(plan.limits[key])
    ]
    if exceeded:
        raise HTTPException(
            status_code=409,
            detail="O uso atual excede o plano escolhido em: " + ", ".join(exceeded) + ".",
        )

    previous = db.get(Plan, subscription.plan_id)
    subscription.plan_id = plan.id
    record_event(
        db, action="billing.plan_changed", actor_user_id=current_user.id, tenant_id=tenant_id,
        entity_type="subscription", entity_id=subscription.id,
        details={"from": previous.code if previous else None, "to": plan.code},
    )
    db.commit()
    return _subscription_out(db, tenant_id)


def _set_cancel(db, tenant_id, current_user, value: bool):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.owner)
    subscription = _locked_subscription(db, tenant_id)
    if subscription.status == "cancelled":
        raise HTTPException(status_code=409, detail="A assinatura já está cancelada.")
    if subscription.cancel_at_period_end == value:
        raise HTTPException(status_code=409, detail="Nada a alterar.")
    subscription.cancel_at_period_end = value
    record_event(
        db, action="billing.cancel_requested" if value else "billing.cancel_reverted",
        actor_user_id=current_user.id, tenant_id=tenant_id,
        entity_type="subscription", entity_id=subscription.id,
    )
    db.commit()
    return _subscription_out(db, tenant_id)


@router.post("/tenants/{tenant_id}/subscription/cancel")
def cancel_subscription(
    tenant_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Cancela ao fim do período vigente (os dados continuam acessíveis até lá)."""
    return _set_cancel(db, tenant_id, current_user, True)


@router.post("/tenants/{tenant_id}/subscription/resume")
def resume_subscription(
    tenant_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return _set_cancel(db, tenant_id, current_user, False)


# ---------------------------------------------------------------- webhook

def verify_signature(secret: str, body: bytes, header: str | None) -> None:
    """Cabecalho X-Billing-Signature: t=<unix>,v1=<hex hmac-sha256 de "t.body">."""
    if not header:
        raise HTTPException(status_code=400, detail="Assinatura ausente.")
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    try:
        timestamp = int(parts.get("t", ""))
    except ValueError:
        raise HTTPException(status_code=400, detail="Assinatura inválida.")
    if abs(time.time() - timestamp) > WEBHOOK_TOLERANCE_SECONDS:
        raise HTTPException(status_code=400, detail="Assinatura expirada.")
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts.get("v1", "")):
        raise HTTPException(status_code=400, detail="Assinatura inválida.")


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    timestamp = timestamp or int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def _parse_dt(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Data inválida no evento.")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _find_subscription(db, data: dict) -> Subscription | None:
    external = data.get("subscription_id")
    if external:
        found = db.scalar(select(Subscription).where(Subscription.external_subscription_id == str(external))
                          .with_for_update())
        if found:
            return found
    tenant_id = data.get("tenant_id")
    if tenant_id:
        try:
            return db.scalar(select(Subscription).where(Subscription.tenant_id == uuid.UUID(str(tenant_id)))
                             .with_for_update())
        except ValueError:
            return None
    return None


EVENT_STATUS = {
    "payment.succeeded": "active",
    "payment.failed": "past_due",
    "subscription.cancelled": "cancelled",
}


@router.post("/webhook")
async def billing_webhook(
    request: Request,
    x_billing_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if settings.billing_webhook_secret is None:
        raise HTTPException(status_code=503, detail="Webhook de cobrança não configurado.")
    body = await request.body()
    verify_signature(settings.billing_webhook_secret.get_secret_value(), body, x_billing_signature)

    try:
        event = json.loads(body)
        event_id = str(event["id"])
        event_type = str(event["type"])
        data = event.get("data") or {}
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=422, detail="Evento inválido.")

    existing = db.scalar(select(BillingEvent).where(
        BillingEvent.provider == PROVIDER, BillingEvent.external_event_id == event_id,
    ))
    if existing is not None:
        return {"received": True, "duplicate": True}

    subscription = _find_subscription(db, data)
    record = BillingEvent(provider=PROVIDER, external_event_id=event_id[:120], event_type=event_type[:60],
                          subscription_id=subscription.id if subscription else None, payload=event)
    db.add(record)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {"received": True, "duplicate": True}

    applied = False
    if subscription is not None:
        if event_type in EVENT_STATUS:
            subscription.status = EVENT_STATUS[event_type]
            applied = True
        if event_type == "payment.succeeded":
            subscription.current_period_start = _parse_dt(data.get("period_start")) or subscription.current_period_start
            subscription.current_period_end = _parse_dt(data.get("period_end")) or subscription.current_period_end
            subscription.trial_ends_at = None
        if event_type in ("payment.succeeded", "subscription.plan_changed") and data.get("plan_code"):
            plan = db.scalar(select(Plan).where(Plan.code == data["plan_code"]))
            if plan is not None:
                subscription.plan_id = plan.id
                applied = True
        if data.get("customer_id"):
            subscription.external_customer_id = str(data["customer_id"])[:100]
        if data.get("subscription_id"):
            subscription.external_subscription_id = str(data["subscription_id"])[:100]
        subscription.provider = PROVIDER
        record_event(db, action=f"billing.webhook.{event_type}"[:60], tenant_id=subscription.tenant_id,
                     entity_type="subscription", entity_id=subscription.id,
                     details={"event_id": event_id, "status": subscription.status})

    record.processed_at = datetime.now(timezone.utc) if applied or subscription is not None else None
    db.commit()
    return {"received": True, "duplicate": False, "applied": applied}
