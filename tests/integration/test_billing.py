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
    monkeypatch.setattr(settings, "stripe_price_ids", {
        "starter": "price_starter", "professional": "price_pro", "office": "price_office",
    })
    monkeypatch.setattr(settings, "stripe_pix_enabled", True)


def post_stripe_event(client, event_id, event_type, obj, *, secret=SECRET, live=False):
    body = json.dumps({"id": event_id, "type": event_type, "livemode": live,
                       "created": int(datetime.now(timezone.utc).timestamp()), "data": {"object": obj}}).encode()
    return client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": sign(secret, body)})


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
        return post_stripe_event(client, event_id, event_type, obj, secret=secret)

    monkeypatch.setattr(stripe, "request", stripe_request)
    for _ in range(2):
        response = client.post(f"{base}/change-plan", headers=account.headers, json={"plan_code": "professional"})
        assert response.status_code == 200 and response.json()["redirect_url"] == checkout_url
    assert calls.count(("POST", "checkout/sessions")) == 1
    db.refresh(subscription)
    assert subscription.status == "trialing" and db.get(Plan, subscription.plan_id).code == "starter"

    payload = {"id": "cs_test_1", "mode": "subscription", "payment_status": "paid",
               "client_reference_id": str(subscription.id), "subscription": "sub_1",
               "metadata": {"concilia_checkout_key": subscription.stripe_checkout["key"]}}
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


@pytest.mark.parametrize(("code", "price_id", "amount"), [
    ("starter", "price_starter", 14900), ("professional", "price_pro", 39900), ("office", "price_office", 99900),
])
@pytest.mark.parametrize("method", ["card", "pix"])
def test_checkout_uses_catalog_price(client, subscribed, stripe_settings, monkeypatch, db, code, price_id, amount, method):
    account, subscription = subscribed("starter")
    endpoint = f"/billing/tenants/{account.tenant.id}/subscription/change-plan"
    request_data = {"plan_code": code, "payment_method": method}
    unexpected_amount = {**request_data, "amount": 1}

    def stripe_request(http_method, path, *, data=None, idempotency_key=None):
        if http_method == "GET" and path == f"prices/{price_id}":
            return {"active": True, "currency": "brl", "unit_amount": amount, "product": "prod_expected",
                    "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"}}
        assert http_method == "POST" and path == "checkout/sessions"
        assert data["allowed_payment_method_types[0]"] == method
        assert data["client_reference_id"] == str(subscription.id)
        if method == "card":
            assert data["mode"] == "subscription" and data["line_items[0][price]"] == price_id
        else:
            assert data["mode"] == "payment" and data["line_items[0][price_data][unit_amount]"] == str(amount)
            assert data["line_items[0][price_data][product]"] == "prod_expected"
        return {"id": "cs_test_checkout", "status": "open", "url": "https://checkout.stripe.com/test"}

    monkeypatch.setattr(stripe, "request", stripe_request)
    assert client.post(endpoint, json=request_data).status_code == 401
    assert client.post(endpoint, headers=account.headers, json=unexpected_amount).status_code == 422
    assert client.post(endpoint, headers=account.headers, json={"plan_code": "enterprise", "payment_method": method}).status_code == 409
    response = client.post(endpoint, headers=account.headers, json=request_data)
    assert response.status_code == 200 and response.json()["redirect_url"] == "https://checkout.stripe.com/test"
    db.refresh(subscription)
    assert subscription.status == "trialing" and db.get(Plan, subscription.plan_id).code == "starter"


def test_pix_confirmation_reversal_and_premium_isolation(client, subscribed, stripe_settings, monkeypatch, db, factory):
    account, subscription = subscribed("starter", trial_ends_at=datetime.now(timezone.utc) - timedelta(days=1))
    outsider, _ = subscribed("professional")
    admin = factory.member(account.tenant, role="admin")
    base = f"/billing/tenants/{account.tenant.id}/subscription"
    change = {"plan_code": "professional", "payment_method": "pix"}
    company_headers = account.company_headers()
    assert client.post(f"{base}/change-plan", headers=outsider.headers, json=change).status_code == 404
    assert client.post(f"{base}/change-plan", headers=admin.headers, json=change).status_code == 403
    assert client.get("/ai-agent/capabilities", headers=company_headers).status_code == 402
    session = {"id": "cs_test_pix", "status": "open", "url": "https://checkout.stripe.com/pix"}
    price = {"active": True, "currency": "brl", "unit_amount": 39900, "product": "prod_expected",
             "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"}}

    def stripe_request(method, path, *, data=None, idempotency_key=None):
        if path == "prices/price_pro":
            return price
        if path == "checkout/sessions":
            return session
        assert path == "checkout/sessions/cs_test_pix?expand[]=payment_intent.latest_charge"
        return session

    monkeypatch.setattr(stripe, "request", stripe_request)
    assert client.post(f"{base}/change-plan", headers=account.headers, json=change).status_code == 200
    db.refresh(subscription)
    session.update(status="complete", mode="payment", payment_status="unpaid", client_reference_id=str(subscription.id),
                   metadata={"concilia_checkout_key": subscription.stripe_checkout["key"]}, currency="brl", amount_total=39900)
    assert not post_stripe_event(client, "evt_unpaid", "checkout.session.completed", session).json()["applied"]
    assert client.get("/fiscal/findings", headers=company_headers).status_code == 402
    session.update(payment_status="paid", payment_intent={
        "id": "pi_test_pix", "currency": "brl", "amount_received": 1,
        "status": "succeeded", "latest_charge": {
            "amount_refunded": 0, "disputed": False, "payment_method_details": {"type": "pix"},
        },
    })

    kind = "checkout.session.async_payment_succeeded"
    assert post_stripe_event(client, "evt_untrusted", kind, session, secret="invalid").status_code == 400
    assert post_stripe_event(client, "evt_wrong_mode", kind, session, live=True).status_code == 400
    assert post_stripe_event(client, "evt_wrong_price", kind, session).status_code == 409
    session["payment_intent"]["amount_received"] = 39900
    assert post_stripe_event(client, "evt_paid_pix", kind, session).json()["applied"]
    assert post_stripe_event(client, "evt_paid_pix", kind, session).json()["duplicate"]
    assert not post_stripe_event(client, "evt_paid_pix_late", "checkout.session.completed", session).json()["applied"]
    assert client.get("/fiscal/findings", headers=company_headers).status_code == 200
    assert client.get("/ai-agent/capabilities", headers=company_headers).status_code == 200
    assert client.post(f"{base}/change-plan", headers=account.headers, json=change).status_code == 409
    assert client.post(f"{base}/cancel", headers=account.headers).status_code == 409

    db.refresh(subscription)
    subscription.current_period_end = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.flush()
    assert client.get("/fiscal/findings", headers=company_headers).status_code == 402
    subscription.current_period_end = datetime.now(timezone.utc) + timedelta(days=1)
    db.flush()
    assert post_stripe_event(client, "evt_refunded", "charge.refunded", {"payment_intent": "pi_test_pix"}).json()["applied"]
    assert client.get("/ai-agent/capabilities", headers=company_headers).status_code == 402


def test_starter_cannot_access_premium_routes(client, subscribed, stripe_settings):
    account, _ = subscribed("starter")
    for url in ["/ai-agent/capabilities", "/fiscal/findings", "/tax/cbs/summary", "/reports/fiscal_documents", "/reports/tax"]:
        assert client.get(url, headers=account.company_headers()).status_code == 403
    assert client.get("/dashboard", headers=account.company_headers()).status_code == 200


def test_card_upgrade_requires_paid_invoice_with_new_price(client, subscribed, stripe_settings, monkeypatch, db):
    account, subscription = subscribed(
        "starter", status="active", provider="stripe", external_subscription_id="sub_upgrade",
        external_customer_id="cus_upgrade", trial_ends_at=None,
    )
    now = int(datetime.now(timezone.utc).timestamp())
    invoice = {"id": "in_upgrade", "status": "open"}
    line = {"pricing": {"price_details": {"price": "price_starter"}}}
    remote = {"id": "sub_upgrade", "status": "active", "customer": "cus_upgrade",
              "cancel_at_period_end": False, "latest_invoice": invoice,
              "metadata": {"concilia_subscription_id": str(subscription.id)},
              "items": {"data": [{"id": "si_upgrade", "quantity": 1, "price": {"id": "price_pro"},
                                   "current_period_start": now, "current_period_end": now + 86400}]}}

    def stripe_request(method, path, **kwargs):
        if path == "invoices/in_upgrade/lines?limit=100":
            return {"data": [line]}
        assert path == "subscriptions/sub_upgrade?expand[]=latest_invoice"
        return remote

    monkeypatch.setattr(stripe, "request", stripe_request)
    result = post_stripe_event(client, "evt_open", "customer.subscription.updated", {"id": "sub_upgrade"})
    assert not result.json()["applied"]
    invoice["status"] = "paid"
    payload = {"parent": {"subscription_details": {"subscription": "sub_upgrade"}}, "id": "in_upgrade"}
    assert not post_stripe_event(client, "evt_previous_price", "invoice.paid", payload).json()["applied"]
    assert client.get("/ai-agent/capabilities", headers=account.company_headers()).status_code == 403
    line["pricing"]["price_details"]["price"] = "price_pro"
    assert post_stripe_event(client, "evt_confirmed_upgrade", "invoice.paid", payload).json()["applied"]
    db.refresh(subscription)
    assert db.get(Plan, subscription.plan_id).code == "professional"
    assert client.get("/ai-agent/capabilities", headers=account.company_headers()).status_code == 200


def test_payment_method_portal_is_owner_only_and_uses_existing_customer(client, subscribed, stripe_settings, monkeypatch, factory):
    account, _ = subscribed("professional", provider="stripe", external_customer_id="cus_test_portal")
    path = f"/billing/tenants/{account.tenant.id}/subscription/payment-method"
    def request(method, path, *, data=None, **kwargs):
        assert method == "POST" and path == "billing_portal/sessions"
        assert data["customer"] == "cus_test_portal"
        assert data["flow_data[type]"] == "payment_method_update"
        return {"url": "https://billing.stripe.com/test"}
    monkeypatch.setattr(stripe, "request", request)
    admin = factory.member(account.tenant, role="admin")
    assert client.post(path, headers=admin.headers).status_code == 403
    response = client.post(path, headers=account.headers)
    assert response.status_code == 200 and response.json()["redirect_url"] == "https://billing.stripe.com/test"
