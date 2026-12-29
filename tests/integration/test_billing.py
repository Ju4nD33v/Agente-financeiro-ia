"""Planos, assinatura, limites e webhook de cobranca."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.models import BillingEvent, Plan, Subscription
from app.routes.billing import sign
from app.services import stripe_billing as stripe
from app.services.billing import start_trial
from tests.integration.helpers import csv_bytes, upload

SECRET = "segredo-do-webhook-de-teste"


@pytest.fixture
def subscribed(factory, db):
    def make(plan="starter", **values):
        account = factory.account()
        subscription = start_trial(db, account.tenant.id, plan)
        for key, value in values.items():
            setattr(subscription, key, value)
        db.flush()
        return account, subscription
    return make


def test_plans_are_public(client):
    plans = client.get("/billing/plans").json()
    assert [p["code"] for p in plans] == ["starter", "professional", "office", "enterprise"]


def test_subscription_overview(client, subscribed):
    account, _ = subscribed()
    data = client.get(f"/billing/tenants/{account.tenant.id}/subscription", headers=account.headers).json()
    assert data["plan"]["code"] == "starter"
    assert data["usage"]["companies"] == {"used": 1, "limit": 1, "label": "empresas"}
    assert data["blocked"] is False


def test_company_limit(client, subscribed):
    account, _ = subscribed()
    response = client.post("/companies/", headers=account.headers, json={
        "tenant_id": str(account.tenant.id), "legal_name": "Outra LTDA", "cnpj": "11222333000181"})
    assert response.status_code == 403
    assert "empresas" in response.json()["detail"]


def test_expired_trial_blocks_new_documents(client, subscribed):
    account, _ = subscribed("professional", trial_ends_at=datetime.now(timezone.utc) - timedelta(days=1))
    response = upload(client, account, csv_bytes([("2026-11-01", "X", "1.00")]))
    assert response.status_code == 402
    # Consultas continuam liberadas.
    assert client.get("/documents/", headers=account.company_headers()).status_code == 200


def test_change_plan_rules(client, subscribed, factory):
    account, _ = subscribed("professional")
    factory.company(account.tenant)
    url = f"/billing/tenants/{account.tenant.id}/subscription/change-plan"

    admin = factory.member(account.tenant, role="admin")
    assert client.post(url, headers=admin.headers, json={"plan_code": "office"}).status_code == 403

    downgrade = client.post(url, headers=account.headers, json={"plan_code": "starter"})
    assert downgrade.status_code == 409 and "empresas" in downgrade.json()["detail"]

    upgrade = client.post(url, headers=account.headers, json={"plan_code": "office"})
    assert upgrade.status_code == 200 and upgrade.json()["plan"]["code"] == "office"
    assert client.post(url, headers=account.headers, json={"plan_code": "office"}).status_code == 409


def test_cancel_and_resume(client, subscribed):
    account, _ = subscribed()
    base = f"/billing/tenants/{account.tenant.id}/subscription"
    cancelled = client.post(f"{base}/cancel", headers=account.headers).json()
    assert cancelled["subscription"]["cancel_at_period_end"] is True
    assert client.post(f"{base}/cancel", headers=account.headers).status_code == 409
    resumed = client.post(f"{base}/resume", headers=account.headers).json()
    assert resumed["subscription"]["cancel_at_period_end"] is False


@pytest.fixture
def webhook_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_webhook_secret", SecretStr(SECRET))


def post_event(client, event, secret=SECRET, timestamp=None):
    body = json.dumps(event).encode()
    return client.post("/billing/webhook", content=body, headers={
        "X-Billing-Signature": sign(secret, body, timestamp), "Content-Type": "application/json"})


def test_webhook_requires_configuration(client):
    response = client.post("/billing/webhook", content=b"{}")
    assert response.status_code == 503


def test_webhook_signature(client, webhook_secret):
    event = {"id": "evt_1", "type": "payment.succeeded", "data": {}}
    assert post_event(client, event, secret="outro").status_code == 400
    old = int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp())
    assert post_event(client, event, timestamp=old).status_code == 400
    assert client.post("/billing/webhook", content=b"{}").status_code == 400


def test_webhook_payment_flow_is_idempotent(client, subscribed, webhook_secret, db):
    account, subscription = subscribed()
    period_end = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    paid = {"id": "evt_pay", "type": "payment.succeeded",
            "data": {"tenant_id": str(account.tenant.id), "subscription_id": "sub_123", "customer_id": "cus_1",
                     "plan_code": "professional", "period_start": datetime.now(timezone.utc).isoformat(),
                     "period_end": period_end}}
    first = post_event(client, paid)
    assert first.status_code == 200 and first.json()["applied"] is True
    assert post_event(client, paid).json()["duplicate"] is True

    db.refresh(subscription)
    assert subscription.status == "active" and subscription.trial_ends_at is None
    assert subscription.external_subscription_id == "sub_123"
    assert db.get(Plan, subscription.plan_id).code == "professional"

    failed = post_event(client, {"id": "evt_fail", "type": "payment.failed", "data": {"subscription_id": "sub_123"}})
    assert failed.status_code == 200
    db.refresh(subscription)
    assert subscription.status == "past_due"
    assert len(db.scalars(select(BillingEvent).where(BillingEvent.subscription_id == subscription.id)).all()) == 2


@pytest.fixture
def stripe_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "stripe_secret_key", SecretStr("sk_test_fake"))
    monkeypatch.setattr(settings, "stripe_webhook_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "stripe_price_ids", {"starter": "price_starter", "professional": "price_pro"})


def test_stripe_checkout_and_subscription_lifecycle(client, subscribed, stripe_settings, monkeypatch, db):
    account, subscription = subscribed()
    base = f"/billing/tenants/{account.tenant.id}/subscription"
    checkout_url = "https://checkout.stripe.com/c/pay/cs_test_1"
    session = {"id": "cs_test_1", "status": "open", "url": checkout_url}
    price = {"active": True, "currency": "brl", "unit_amount": 39900,
             "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"}}
    start = int(datetime.now(timezone.utc).timestamp())
    remote = {"id": "sub_1", "status": "active", "customer": "cus_1", "cancel_at_period_end": False,
              "metadata": {"concilia_subscription_id": str(subscription.id)},
              "items": {"data": [{"id": "si_1", "quantity": 1, "price": {"id": "price_pro"},
                                   "current_period_start": start, "current_period_end": start + 86400}]}}
    calls = []

    def stripe_request(method, path, *, data=None, idempotency_key=None):
        calls.append((method, path))
        if path.startswith("prices/"):
            return price
        if path == "checkout/sessions":
            assert data["mode"] == "subscription" and data["line_items[0][price]"] == "price_pro"
            assert data["client_reference_id"] == str(subscription.id) and idempotency_key
            return session
        if path.startswith("checkout/sessions/"):
            return session
        if path == "subscriptions/sub_1":
            remote["cancel_at_period_end"] = data["cancel_at_period_end"] == "true"
            return remote
        if path == "subscriptions/sub_1?expand[]=latest_invoice":
            return remote
        raise AssertionError((method, path))

    def send(event_id, event_type, obj, *, secret=SECRET):
        body = json.dumps({"id": event_id, "type": event_type, "data": {"object": obj}}).encode()
        return client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": sign(secret, body)})

    monkeypatch.setattr(stripe, "request", stripe_request)
    for _ in range(2):
        response = client.post(f"{base}/change-plan", headers=account.headers, json={"plan_code": "professional"})
        assert response.status_code == 200 and response.json()["redirect_url"] == checkout_url
    assert calls.count(("POST", "checkout/sessions")) == 1
    db.refresh(subscription)
    assert subscription.status == "trialing" and db.get(Plan, subscription.plan_id).code == "starter"

    payload = {"id": "cs_test_1", "mode": "subscription", "payment_status": "paid",
               "client_reference_id": str(subscription.id), "subscription": "sub_1"}
    assert send("evt_checkout", "checkout.session.completed", payload, secret="invalid").status_code == 400
    assert send("evt_unpaid", "checkout.session.completed", {**payload, "payment_status": "unpaid"}).json()["applied"] is False
    assert send("evt_checkout", "checkout.session.completed", payload).json()["applied"] is True
    assert send("evt_checkout", "checkout.session.completed", payload).json()["duplicate"] is True
    db.refresh(subscription)
    assert subscription.status == "active" and subscription.stripe_checkout is None
    assert db.get(Plan, subscription.plan_id).code == "professional"
    assert client.post(f"{base}/cancel", headers=account.headers).json()["subscription"]["cancel_at_period_end"]
    assert not client.post(f"{base}/resume", headers=account.headers).json()["subscription"]["cancel_at_period_end"]

    remote["status"] = "past_due"
    assert send("evt_late", "customer.subscription.updated", {"id": "sub_1"}).json()["applied"]
    db.refresh(subscription)
    assert subscription.status == "past_due"
    remote["status"] = "canceled"
    assert send("evt_closed", "customer.subscription.deleted", {"id": "sub_1"}).json()["applied"]
    assert send("evt_delayed", "customer.subscription.updated", {"id": "sub_1", "status": "active"}).json()["applied"]
    db.refresh(subscription)
    assert subscription.status == "cancelled"
