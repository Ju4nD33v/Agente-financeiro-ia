"""Planos, assinatura, consumo e webhook do gateway de pagamento (comercializacao)."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.database import get_db
from app.models import BillingEvent, Plan, Subscription, Tenant, User
from app.permissions import Role, get_tenant_membership
from app.security import get_current_user
from app.services import billing, stripe_billing as stripe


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
    stripe_enabled = bool(get_settings().stripe_secret_key)
    if found is None:
        return {"subscription": None, "plan": None, "usage": usage, "blocked": False,
                "stripe_enabled": stripe_enabled}
    subscription, plan = found
    limits = plan.limits or {}
    return {
        "subscription": {
            "status": subscription.status,
            "trial_ends_at": subscription.trial_ends_at,
            "current_period_start": subscription.current_period_start,
            "current_period_end": subscription.current_period_end,
            "cancel_at_period_end": subscription.cancel_at_period_end,
            "provider": subscription.provider,
        },
        "stripe_enabled": stripe_enabled,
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
    subscription = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id)
                             .with_for_update().execution_options(populate_existing=True))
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
    stripe_enabled = bool(get_settings().stripe_secret_key)
    if stripe_enabled:
        db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update(key_share=True))
        subscription = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id).with_for_update())
        if subscription is None:
            subscription = Subscription(tenant_id=tenant_id, plan_id=plan.id, status="cancelled")
            db.add(subscription)
            db.flush()
    else:
        subscription = _locked_subscription(db, tenant_id)
    if stripe_enabled or subscription.provider == stripe.PROVIDER:
        return _stripe_plan(db, subscription, plan)
    if subscription.status == "cancelled":
        raise HTTPException(status_code=409, detail="Assinatura cancelada. Contrate um novo plano pelo suporte.")
    if subscription.plan_id == plan.id:
        raise HTTPException(status_code=409, detail="A organização já está neste plano.")
    _check_plan_capacity(db, tenant_id, plan)
    previous = db.get(Plan, subscription.plan_id)
    subscription.plan_id = plan.id
    record_event(
        db, action="billing.plan_changed", actor_user_id=current_user.id, tenant_id=tenant_id,
        entity_type="subscription", entity_id=subscription.id,
        details={"from": previous.code if previous else None, "to": plan.code},
    )
    db.commit()
    return _subscription_out(db, tenant_id)


def _check_plan_capacity(db, tenant_id, plan):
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


def _stripe_plan(db, subscription, plan):
    settings = get_settings()
    price = settings.stripe_price_ids.get(plan.code)
    if not settings.stripe_secret_key:
        raise HTTPException(status_code=503, detail="Stripe não configurada.")
    if plan.price_cents <= 0 or not price:
        raise HTTPException(status_code=409, detail="Plano indisponível para contratação online.")
    _check_plan_capacity(db, subscription.tenant_id, plan)
    stripe.verify_price(stripe.request("GET", f"prices/{price}"), plan)

    if subscription.provider == stripe.PROVIDER and subscription.external_subscription_id:
        remote = stripe.retrieve_subscription(subscription.external_subscription_id)
        if remote["status"] not in ("canceled", "incomplete_expired"):
            item = stripe.item_for(remote)
            if item["price"]["id"] == price:
                raise HTTPException(status_code=409, detail="A organização já está neste plano.")
            portal = stripe.request("POST", "billing_portal/sessions", data={
                "customer": remote["customer"], "return_url": stripe.return_url(),
                "flow_data[type]": "subscription_update_confirm",
                "flow_data[subscription_update_confirm][subscription]": remote["id"],
                "flow_data[subscription_update_confirm][items][0][id]": item["id"],
                "flow_data[subscription_update_confirm][items][0][price]": price,
                "flow_data[after_completion][type]": "redirect",
                "flow_data[after_completion][redirect][return_url]": stripe.return_url() + "&pagamento=confirmando",
            })
            return {"redirect_url": portal["url"]}
    elif subscription.provider and subscription.external_subscription_id and subscription.status != "cancelled":
        raise HTTPException(status_code=409, detail="A assinatura de outro provedor deve ser encerrada primeiro.")

    pending = subscription.stripe_checkout
    if pending:
        session = _stripe_checkout_session(subscription, pending)
        if session["status"] == "complete":
            raise HTTPException(status_code=409, detail="O pagamento está em confirmação. Atualize a página em instantes.")
        if session["status"] == "open":
            if pending["price"] == price:
                subscription.stripe_checkout = {**pending, "id": session["id"]}
                db.commit()
                return {"redirect_url": session["url"]}
            stripe.request("POST", f"checkout/sessions/{session['id']}/expire")

    subscription.stripe_checkout = {
        "key": str(uuid.uuid4()), "price": price, "created": int(time.time()),
        "return_url": stripe.return_url(),
        "customer": subscription.external_customer_id if subscription.provider == stripe.PROVIDER else None,
    }
    tenant_id = subscription.tenant_id
    db.commit()
    subscription = _locked_subscription(db, tenant_id)
    pending = subscription.stripe_checkout
    if not pending or pending["price"] != price:
        raise HTTPException(status_code=409, detail="A contratação mudou. Atualize a página.")
    session = _stripe_checkout_session(subscription, pending)
    if session["status"] != "open":
        raise HTTPException(status_code=409, detail="A sessão não está aberta. Atualize a página.")
    subscription.stripe_checkout = {**pending, "id": session["id"]}
    db.commit()
    return {"redirect_url": session["url"]}


def _stripe_checkout_session(subscription, pending):
    if pending.get("id"):
        return stripe.request("GET", f"checkout/sessions/{pending['id']}")
    if time.time() - pending["created"] >= 23 * 3600:
        raise HTTPException(status_code=409, detail="Sessão pendente. Contate o suporte para reconciliar a contratação.")
    return stripe.create_checkout(subscription, pending)


def _set_cancel(db, tenant_id, current_user, value: bool):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.owner)
    subscription = _locked_subscription(db, tenant_id)
    if subscription.status == "cancelled":
        raise HTTPException(status_code=409, detail="A assinatura já está cancelada.")
    if subscription.cancel_at_period_end == value:
        raise HTTPException(status_code=409, detail="Nada a alterar.")
    if subscription.provider == stripe.PROVIDER:
        if not get_settings().stripe_secret_key:
            raise HTTPException(status_code=503, detail="Stripe não configurada.")
        remote = stripe.request("POST", f"subscriptions/{subscription.external_subscription_id}",
                                data={"cancel_at_period_end": str(value).lower()})
        subscription.cancel_at_period_end = remote["cancel_at_period_end"]
    else:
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


@router.post("/tenants/{tenant_id}/subscription/payment-method")
def stripe_payment_method(
    tenant_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    get_tenant_membership(tenant_id, current_user, db, min_role=Role.owner)
    subscription = _locked_subscription(db, tenant_id)
    if not get_settings().stripe_secret_key:
        raise HTTPException(status_code=503, detail="Stripe não configurada.")
    if subscription.provider != stripe.PROVIDER or not subscription.external_customer_id:
        raise HTTPException(status_code=409, detail="Não há cliente Stripe para esta assinatura.")
    session = stripe.request("POST", "billing_portal/sessions", data={
        "customer": subscription.external_customer_id, "return_url": stripe.return_url(),
        "flow_data[type]": "payment_method_update",
        "flow_data[after_completion][type]": "redirect",
        "flow_data[after_completion][redirect][return_url]": stripe.return_url(),
    })
    return {"redirect_url": session["url"]}


# ---------------------------------------------------------------- webhook

def verify_signature(secret: str, body: bytes, header: str | None) -> None:
    """Cabecalho X-Billing-Signature: t=<unix>,v1=<hex hmac-sha256 de "t.body">."""
    if not header:
        raise HTTPException(status_code=400, detail="Assinatura ausente.")
    parts = [item.strip().split("=", 1) for item in header.split(",") if "=" in item]
    try:
        timestamp = int(next((value for key, value in parts if key == "t"), ""))
    except ValueError:
        raise HTTPException(status_code=400, detail="Assinatura inválida.")
    if abs(time.time() - timestamp) > WEBHOOK_TOLERANCE_SECONDS:
        raise HTTPException(status_code=400, detail="Assinatura expirada.")
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected.encode(), value.encode()) for key, value in parts if key == "v1"):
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

STRIPE_EVENTS = {
    "checkout.session.completed", "customer.subscription.updated", "customer.subscription.deleted",
}


@router.post("/stripe/webhook")
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    secret = get_settings().stripe_webhook_secret
    if secret is None:
        raise HTTPException(status_code=503, detail="Webhook Stripe não configurado.")
    body = await request.body()
    verify_signature(secret.get_secret_value(), body, stripe_signature)
    try:
        event = json.loads(body)
        if not isinstance(event["id"], str) or not isinstance(event["type"], str):
            raise ValueError
        payload = event["data"]["object"]
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=422, detail="Evento Stripe inválido.") from None
    if event["type"] not in STRIPE_EVENTS:
        return {"received": True, "applied": False}
    return await run_in_threadpool(_sync_stripe_event, db, event, payload)


def _sync_stripe_event(db, event, payload):
    checkout = event["type"] == "checkout.session.completed"
    if checkout and (payload.get("mode") != "subscription" or payload.get("payment_status") != "paid"):
        return {"received": True, "applied": False}
    external = payload.get("subscription" if checkout else "id")
    if not external:
        return {"received": True, "applied": False}
    if checkout:
        try:
            local_id = uuid.UUID(payload.get("client_reference_id") or "")
        except ValueError:
            return {"received": True, "applied": False}
        query = select(Subscription).where(Subscription.id == local_id)
    else:
        query = select(Subscription).where(Subscription.provider == stripe.PROVIDER,
                                           Subscription.external_subscription_id == external)
    subscription = db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if subscription is None:
        return {"received": True, "applied": False}
    if db.scalar(select(BillingEvent.id).where(
        BillingEvent.provider == stripe.PROVIDER, BillingEvent.external_event_id == event["id"],
    )):
        return {"received": True, "duplicate": True}
    pending = subscription.stripe_checkout
    if checkout and (not pending or pending.get("id", payload["id"]) != payload["id"]):
        return {"received": True, "applied": False}

    # Leia o estado atual sob a trava da organização, pois eventos podem chegar fora de ordem.
    remote = stripe.retrieve_subscription(external)
    if remote.get("metadata", {}).get("concilia_subscription_id") != str(subscription.id):
        return {"received": True, "applied": False}
    item = stripe.item_for(remote)
    price = item["price"]["id"]
    if checkout and price != pending["price"]:
        raise HTTPException(status_code=409, detail="Preço da sessão Stripe divergente.")
    plan_codes = get_settings().stripe_price_ids
    code = next((key for key, value in plan_codes.items() if value == price), None)
    plan = db.scalar(select(Plan).where(Plan.code == code)) if code else None
    if plan is None:
        raise HTTPException(status_code=409, detail="Preço da assinatura Stripe sem plano vinculado.")
    if not stripe.apply_subscription(subscription, remote, plan):
        raise HTTPException(status_code=409, detail="Assinatura Stripe aguardando confirmação.")
    if checkout:
        subscription.stripe_checkout = None
    db.add(BillingEvent(provider=stripe.PROVIDER, external_event_id=event["id"], event_type=event["type"],
                        subscription_id=subscription.id, processed_at=datetime.now(timezone.utc)))
    record_event(db, action=f"billing.stripe.{event['type']}"[:60], tenant_id=subscription.tenant_id,
                 entity_type="subscription", entity_id=subscription.id,
                 details={"event_id": event["id"], "status": subscription.status, "plan": plan.code})
    db.commit()
    return {"received": True, "applied": True}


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
    if subscription is not None and subscription.provider != stripe.PROVIDER and not subscription.stripe_checkout:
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
