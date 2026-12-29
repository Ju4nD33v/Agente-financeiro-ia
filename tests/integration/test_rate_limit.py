import uuid

import pytest

from app.config import get_settings
from app.rate_limit import limiter
from tests.integration.helpers import legal_acceptance
from tests.integration.helpers import PASSWORD


@pytest.fixture
def limits_on(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "login_rate_limit", "3/minute")
    monkeypatch.setattr(settings, "register_rate_limit", "2/hour")
    limiter.reset()
    limiter.enabled = True
    yield
    limiter.enabled = False
    limiter.reset()


def test_login_is_blocked_after_limit(client, factory, limits_on):
    user = factory.user()
    wrong = {"email": user.email, "password": "SenhaErrada999"}

    statuses = [client.post("/auth/login", json=wrong).status_code for _ in range(3)]
    blocked = client.post("/auth/login", json=wrong)
    # Nem a senha correta passa enquanto o limite vale.
    correct = client.post("/auth/login", json={"email": user.email, "password": PASSWORD})

    assert statuses == [401, 401, 401]
    assert blocked.status_code == 429
    assert blocked.json()["detail"].startswith("Muitas tentativas")
    assert int(blocked.headers["retry-after"]) > 0
    assert correct.status_code == 429


def test_register_is_blocked_after_limit(client, limits_on):
    def register():
        return client.post("/auth/register", json={
            **legal_acceptance(),
            "full_name": "Teste Limite",
            "email": f"limite-{uuid.uuid4().hex[:8]}@example.com",
            "password": PASSWORD,
            "tenant_name": "Org Limite",
            "tenant_type": "accounting_office",
        })

    assert [register().status_code for _ in range(2)] == [201, 201]
    assert register().status_code == 429


def test_other_routes_are_not_limited(client, factory, limits_on):
    account = factory.account()

    statuses = {client.get("/auth/me", headers=account.headers).status_code for _ in range(10)}

    assert statuses == {200}


def test_rate_limit_responses_keep_security_headers(client, factory, limits_on):
    user = factory.user()
    for _ in range(3):
        client.post("/auth/login", json={"email": user.email, "password": "x"})

    blocked = client.post("/auth/login", json={"email": user.email, "password": "x"})

    assert blocked.status_code == 429
    assert blocked.headers["x-content-type-options"] == "nosniff"
    assert "x-request-id" in blocked.headers
