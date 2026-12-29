"""Integração com Checkout, Billing e Portal da Stripe."""

import logging
from calendar import monthrange
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException

from app.config import get_settings


logger = logging.getLogger(__name__)
PROVIDER = "stripe"
PIX_PROVIDER = "stripe_pix"
MANAGED_PROVIDERS = {PROVIDER, PIX_PROVIDER}
STATUSES = {
    "active": "active",
    "trialing": "trialing",
    "past_due": "past_due",
    "unpaid": "cancelled",
    "canceled": "cancelled",
    "incomplete_expired": "cancelled",
    "paused": "cancelled",
}


def request(method, path, *, data=None, idempotency_key=None):
    settings = get_settings()
    headers = {"Stripe-Version": "2026-12-16.endive"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        response = httpx.request(
            method, f"https://api.stripe.com/v1/{path}", data=data,
            auth=(settings.stripe_secret_key.get_secret_value(), ""), headers=headers, timeout=8,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Falha na API da Stripe: %s", type(error).__name__)
        raise HTTPException(status_code=502, detail="Stripe indisponível. Tente novamente.") from None


def verify_price(price, plan):
    if (not price["active"] or price["currency"] != "brl" or price["unit_amount"] != plan.price_cents
            or (price.get("recurring") or {}).get("interval") != "month"
            or price["recurring"].get("interval_count") != 1
            or price["recurring"].get("usage_type") != "licensed"):
        raise HTTPException(status_code=503, detail="Preço mensal do plano não corresponde ao cadastro na Stripe.")


def return_url():
    return get_settings().app_base_url.rstrip("/") + "/app/#/configuracoes?aba=plano"


def create_checkout(subscription, pending):
    data = {
        "line_items[0][quantity]": "1",
        "adaptive_pricing[enabled]": "false",
        "client_reference_id": str(subscription.id),
        "metadata[concilia_checkout_key]": pending["key"],
        "success_url": pending["return_url"] + "&pagamento=confirmando",
        "cancel_url": pending["return_url"],
    }
    if pending.get("method") == "pix":
        data.update({
            "mode": "payment",
            "allowed_payment_method_types[0]": "pix",
            "line_items[0][price_data][currency]": "brl",
            "line_items[0][price_data][product]": pending["product"],
            "line_items[0][price_data][unit_amount]": str(pending["amount"]),
        })
    else:
        data.update({
            "mode": "subscription",
            "allowed_payment_method_types[0]": "card",
            "line_items[0][price]": pending["price"],
            "subscription_data[metadata][concilia_subscription_id]": str(subscription.id),
        })
    if pending.get("customer"):
        data["customer"] = pending["customer"]
    return request("POST", "checkout/sessions", data=data, idempotency_key=pending["key"])


def retrieve_subscription(external_id):
    return request("GET", f"subscriptions/{external_id}?expand[]=latest_invoice")


def upgrade_portal_configuration():
    configs = request("GET", "billing_portal/configurations?active=true&is_default=true&limit=1")["data"]
    if configs:
        updates = configs[0]["features"]["subscription_update"]
        if updates["enabled"] and updates["proration_behavior"] == "always_invoice":
            return configs[0]["id"]
    raise HTTPException(status_code=503, detail="Configure a cobrança imediata de diferenças no Portal Stripe.")


def has_paid_invoice_for_price(remote, price: str) -> bool:
    invoice = remote.get("latest_invoice")
    if not invoice or invoice["status"] != "paid":
        return False
    items = request("GET", f"invoices/{invoice['id']}/lines?limit=100")["data"]
    return any(((item.get("pricing") or {}).get("price_details") or {}).get("price") == price for item in items)


def item_for(remote):
    items = remote["items"]["data"]
    if len(items) != 1 or items[0]["quantity"] != 1:
        raise HTTPException(status_code=409, detail="A assinatura Stripe deve ter um único plano.")
    return items[0]


def apply_subscription(subscription, remote, plan):
    current_status = STATUSES.get(remote["status"])
    if current_status is None:
        return False
    item = item_for(remote)
    end = item["current_period_end"]
    if current_status == "past_due" and remote.get("latest_invoice"):
        end = min(end, remote["latest_invoice"]["created"])
    subscription.plan_id = plan.id
    subscription.status = current_status
    subscription.provider = PROVIDER
    subscription.stripe_pix_payment_id = None
    subscription.external_customer_id = remote["customer"]
    subscription.external_subscription_id = remote["id"]
    subscription.current_period_start = datetime.fromtimestamp(item["current_period_start"], timezone.utc)
    subscription.current_period_end = datetime.fromtimestamp(end, timezone.utc)
    trial_end = remote.get("trial_end")
    subscription.trial_ends_at = datetime.fromtimestamp(trial_end, timezone.utc) if trial_end else None
    subscription.cancel_at_period_end = bool(remote["cancel_at_period_end"])
    return True


def confirmed_pix(session, pending, subscription):
    if (session["mode"] != "payment" or session["status"] != "complete" or session["payment_status"] != "paid"
            or session["client_reference_id"] != str(subscription.id)
            or session.get("metadata", {}).get("concilia_checkout_key") != pending["key"]):
        raise HTTPException(status_code=409, detail="Sessão Pix não confirmada.")
    intent = session["payment_intent"]
    charge = intent["latest_charge"]
    if (session["currency"] != "brl" or session["amount_total"] != pending["amount"]
            or intent["currency"] != "brl" or intent["amount_received"] != pending["amount"]
            or intent["status"] != "succeeded" or charge["payment_method_details"]["type"] != "pix"):
        raise HTTPException(status_code=409, detail="Pagamento Pix divergente do plano contratado.")
    return intent, charge


def apply_pix(subscription, plan, session, intent, charge, confirmed_at):
    year = confirmed_at.year + (confirmed_at.month == 12)
    month = confirmed_at.month % 12 + 1
    day = min(confirmed_at.day, monthrange(year, month)[1])
    subscription.plan_id = plan.id
    subscription.provider = PIX_PROVIDER
    subscription.external_customer_id = session.get("customer") or subscription.external_customer_id
    subscription.external_subscription_id = None
    subscription.stripe_pix_payment_id = intent["id"]
    subscription.trial_ends_at = None
    subscription.current_period_start = confirmed_at
    subscription.current_period_end = confirmed_at.replace(year=year, month=month, day=day)
    subscription.cancel_at_period_end = False
    subscription.status = "cancelled" if charge["amount_refunded"] or charge["disputed"] else "active"
