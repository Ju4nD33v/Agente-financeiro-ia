"""Aceite versionado, não presumido e auditado no mesmo commit do cadastro."""
import hashlib
import json
import uuid

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import AuditLog, User
from tests.integration.helpers import legal_acceptance, PASSWORD
from tests.integration.test_auth import registration


def test_terms_are_readable_and_versioned_without_login(client):
    response = client.get("/legal/terms")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["terms"] and data["privacy"]
    content = {k: v for k, v in data.items() if k not in ("version", "sha256", "registration_available")}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False,
                                       separators=(",", ":")).encode()).hexdigest()
    assert data["sha256"] == digest and data["version"].endswith(digest)


@pytest.mark.parametrize("invalid, code", [
    ({"accept_terms": False}, 422),
    ({"accept_terms": "true"}, 422),
    ({"terms_version": "versao-antiga"}, 409),
    ({"accept_terms": None}, 422),
])
def test_register_rejects_missing_false_or_stale_acceptance(client, db, invalid, code):
    payload = registration(**invalid)
    result = client.post("/auth/register", json=payload)
    assert result.status_code == code, result.text
    assert db.scalar(select(User).where(User.email == payload["email"])) is None
    assert not db.scalars(select(AuditLog).where(AuditLog.action == "legal.terms_accepted")).all()


def test_register_missing_fields(client, db):
    payload = registration()
    del payload["accept_terms"]
    del payload["terms_version"]
    assert client.post("/auth/register", json=payload).status_code == 422
    assert db.scalar(select(User).where(User.email == payload["email"])) is None


def test_acceptance_preserves_exact_snapshot_and_audit(client, db):
    document = client.get("/legal/terms").json()
    payload = registration()
    response = client.post("/auth/register", json=payload, headers={"User-Agent": "LegalTest/1"})
    assert response.status_code == 201, response.text
    user = uuid.UUID(response.json()["user"]["id"])
    [event] = db.scalars(select(AuditLog).where(
        AuditLog.action == "legal.terms_accepted", AuditLog.actor_user_id == user)).all()
    assert event.tenant_id == uuid.UUID(response.json()["tenant"]["id"])
    assert event.entity_id == user and event.created_at is not None
    assert event.details == {"source": "registration", "version": document["version"],
                             "sha256": document["sha256"], "document": document}
    assert event.user_agent == "LegalTest/1" and event.ip_address == "testclient"
    assert PASSWORD not in str(event.details)


def test_changed_provider_changes_version_and_blocks_stale_form(client, monkeypatch):
    before = legal_acceptance()
    monkeypatch.setattr(get_settings(), "legal_provider_name", "Fornecedor alterado")
    assert client.get("/legal/terms").json()["version"] != before["terms_version"]
    result = client.post("/auth/register", json=registration(**before))
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "terms_version_mismatch"


def test_production_draft_blocks_new_accounts_but_preserves_login(client, factory, monkeypatch):
    account = factory.account()
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "legal_terms_approved", False)
    assert not client.get("/legal/terms").json()["registration_available"]
    result = client.post("/auth/register", json=registration())
    assert result.status_code == 503
    assert result.json()["detail"]["code"] == "legal_not_published"
    assert client.post("/auth/login", json={"email": account.user.email, "password": PASSWORD}).status_code == 200


def test_new_invitation_cannot_be_accepted_without_terms(client, factory, db):
    import re
    owner = factory.account()
    email = "teste-termos-convite@example.com"
    invitation = client.post(f"/tenants/{owner.tenant.id}/invitations", headers=owner.headers,
                             json={"email": email, "role": "user"})
    assert invitation.status_code == 201, invitation.text
    token = re.search(r"token=([\w-]+)", invitation.json()["accept_url"]).group(1)
    payload = {"token": token, "full_name": "Convidado", "password": PASSWORD}
    assert client.post("/auth/invitations/accept", json=payload).status_code == 422
    assert db.scalar(select(User).where(User.email == email)) is None
    accepted = client.post("/auth/invitations/accept", json={**payload, **legal_acceptance()})
    assert accepted.status_code == 200, accepted.text
    user = db.scalar(select(User).where(User.email == email))
    [event] = db.scalars(select(AuditLog).where(AuditLog.action == "legal.terms_accepted",
                                               AuditLog.actor_user_id == user.id)).all()
    assert event.details["source"] == "invitation"

def test_validation_does_not_echo_sensitive_payload(client):
    secret = "secret-test-value-never-echo"
    result = client.post("/auth/register", json={"password": secret, "accept_terms": False})
    assert result.status_code == 422
    assert secret not in result.text
    assert all("input" not in error and "ctx" not in error for error in result.json()["detail"])
