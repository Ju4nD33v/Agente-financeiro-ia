"""Integração com Checkout, Billing e Portal da Stripe."""

import logging
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException

from app.config import get_settings


logger = logging.getLogger(__name__)
PROVIDER = "stripe"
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
        "mode": "subscription",
        "line_items[0][price]": pending["price"],
        "line_items[0][quantity]": "1",
        "payment_method_types[0]": "card",
        "adaptive_pricing[enabled]": "false",
        "client_reference_id": str(subscription.id),
        "subscription_data[metadata][concilia_subscription_id]": str(subscription.id),
        "success_url": pending["return_url"] + "&pagamento=confirmando",
        "cancel_url": pending["return_url"],
    }
    if pending.get("customer"):
        data["customer"] = pending["customer"]
    return request("POST", "checkout/sessions", data=data, idempotency_key=pending["key"])


def retrieve_subscription(external_id):
    return request("GET", f"subscriptions/{external_id}?expand[]=latest_invoice")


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
    subscription.external_customer_id = remote["customer"]
    subscription.external_subscription_id = remote["id"]
    subscription.current_period_start = datetime.fromtimestamp(item["current_period_start"], timezone.utc)
    subscription.current_period_end = datetime.fromtimestamp(end, timezone.utc)
    trial_end = remote.get("trial_end")
    subscription.trial_ends_at = datetime.fromtimestamp(trial_end, timezone.utc) if trial_end else None
    subscription.cancel_at_period_end = bool(remote["cancel_at_period_end"])
    return True
