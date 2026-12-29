"""Sessoes, senha, convites e membros (Modulos 9 e 10)."""

import re

import pytest
from sqlalchemy import select

from app.models import Membership, Subscription
from app.services import mailer
from tests.integration.helpers import legal_acceptance
from tests.integration.helpers import PASSWORD


@pytest.fixture
def outbox(monkeypatch):
    messages = []
    monkeypatch.setattr(mailer, "outbox", messages)
    return messages


def login(client, email, password=PASSWORD):
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_register_starts_trial(client, db):
    response = client.post("/auth/register", json={
        **legal_acceptance(),
        "full_name": "Fulano", "email": "novo-trial@example.com", "password": "SenhaForte123",
        "tenant_name": "Escritório", "tenant_type": "accounting_office",
    })
    assert response.status_code == 201
    subscription = db.scalar(select(Subscription).where(Subscription.tenant_id == response.json()["tenant"]["id"]))
    assert subscription.status == "trialing" and subscription.trial_ends_at is not None


def test_refresh_rotation_and_reuse_detection(client, factory):
    account = factory.account()
    tokens = login(client, account.user.email)
    assert tokens["refresh_token"]

    rotated = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert rotated.status_code == 200
    new = rotated.json()
    assert new["refresh_token"] != tokens["refresh_token"]
    assert client.get("/auth/me", headers=bearer(new)).status_code == 200

    # Reuso do token antigo: todas as sessoes caem.
    reused = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert reused.status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": new["refresh_token"]}).status_code == 401
    assert client.get("/auth/me", headers=bearer(new)).status_code == 401


def test_logout_and_sessions(client, factory):
    account = factory.account()
    first = login(client, account.user.email)
    second = login(client, account.user.email)

    sessions = client.get("/auth/sessions", headers=bearer(first)).json()
    assert len(sessions) == 2

    assert client.post("/auth/logout", json={"refresh_token": first["refresh_token"]}).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]}).status_code == 401
    assert len(client.get("/auth/sessions", headers=bearer(second)).json()) == 1

    revoke = client.delete(f"/auth/sessions/{sessions[0]['id']}", headers=bearer(second))
    assert revoke.status_code == 204


def test_logout_all_invalidates_access_tokens(client, factory):
    account = factory.account()
    tokens = login(client, account.user.email)
    assert client.post("/auth/logout-all", headers=bearer(tokens)).status_code == 204
    assert client.get("/auth/me", headers=bearer(tokens)).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    # Login novo funciona.
    assert client.get("/auth/me", headers=bearer(login(client, account.user.email))).status_code == 200


def test_change_password(client, factory):
    account = factory.account()
    tokens = login(client, account.user.email)
    wrong = client.post("/auth/change-password", headers=bearer(tokens),
                        json={"current_password": "errada", "new_password": "NovaSenha456"})
    assert wrong.status_code == 400

    changed = client.post("/auth/change-password", headers=bearer(tokens),
                          json={"current_password": PASSWORD, "new_password": "NovaSenha456"})
    assert changed.status_code == 200
    assert client.get("/auth/me", headers=bearer(tokens)).status_code == 401
    assert client.get("/auth/me", headers=bearer(changed.json())).status_code == 200
    login(client, account.user.email, "NovaSenha456")


def test_password_reset_flow(client, factory, outbox):
    account = factory.account()
    unknown = client.post("/auth/password-reset/request", json={"email": "ninguem@example.com"})
    known = client.post("/auth/password-reset/request", json={"email": account.user.email})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(outbox) == 1

    token = re.search(r"token=([\w-]+)", outbox[0].get_content()).group(1)
    assert client.post("/auth/password-reset/confirm",
                       json={"token": token, "new_password": "Redefinida789"}).status_code == 204
    # Uso unico
    assert client.post("/auth/password-reset/confirm",
                       json={"token": token, "new_password": "Outra789000"}).status_code == 400
    login(client, account.user.email, "Redefinida789")


def test_invitation_for_new_user(client, factory, outbox):
    owner = factory.account()
    response = client.post(f"/tenants/{owner.tenant.id}/invitations", headers=owner.headers,
                           json={"email": "Convidado@Example.com", "role": "user", "all_companies": False,
                                 "company_ids": [str(owner.company.id)]})
    assert response.status_code == 201, response.text
    assert response.json()["email"] == "convidado@example.com"
    token = re.search(r"token=([\w-]+)", outbox[0].get_content()).group(1)

    incomplete = client.post("/auth/invitations/accept", json={"token": token})
    assert incomplete.status_code == 422
    accepted = client.post("/auth/invitations/accept",
                           json={**legal_acceptance(), "token": token, "full_name": "Convidado", "password": "SenhaConvite1"})
    assert accepted.status_code == 200

    me = client.get("/auth/me", headers=bearer(accepted.json())).json()
    assert me["memberships"][0]["role"] == "user"
    assert [c["id"] for c in me["memberships"][0]["companies"]] == [str(owner.company.id)]

    # Perfil user so consulta.
    headers = {**bearer(accepted.json()), "X-Company-Id": str(owner.company.id)}
    assert client.get("/financial/entries", headers=headers).status_code == 200
    assert client.post("/financial/entries", headers=headers, json={
        "kind": "payable", "description": "x", "amount": "1.00", "due_date": "2026-12-01"}).status_code == 403

    again = client.post("/auth/invitations/accept",
                        json={**legal_acceptance(), "token": token, "full_name": "Convidado", "password": "SenhaConvite1"})
    assert again.status_code == 400


def test_invitation_for_existing_user_requires_login(client, factory, outbox):
    owner = factory.account()
    other = factory.account()
    client.post(f"/tenants/{owner.tenant.id}/invitations", headers=owner.headers,
                json={"email": other.user.email, "role": "accountant"})
    token = re.search(r"token=([\w-]+)", outbox[0].get_content()).group(1)

    assert client.post("/auth/invitations/accept", json={"token": token}).status_code == 401
    wrong_user = client.post("/auth/invitations/accept", json={"token": token}, headers=owner.headers)
    assert wrong_user.status_code == 403
    accepted = client.post("/auth/invitations/accept", json={**legal_acceptance(), "token": token}, headers=other.headers)
    assert accepted.status_code == 200


def test_invitation_rules(client, factory, outbox):
    owner = factory.account()
    admin = factory.member(owner.tenant, role="admin")
    accountant = factory.member(owner.tenant, role="accountant")
    url = f"/tenants/{owner.tenant.id}/invitations"

    assert client.post(url, headers=accountant.headers, json={"email": "a@example.com"}).status_code == 403
    assert client.post(url, headers=admin.headers, json={"email": "a@example.com", "role": "owner"}).status_code == 403
    assert client.post(url, headers=owner.headers, json={"email": admin.user.email}).status_code == 409

    first = client.post(url, headers=owner.headers, json={"email": "b@example.com"}).json()
    second = client.post(url, headers=owner.headers, json={"email": "b@example.com"}).json()
    pending = client.get(url, headers=owner.headers).json()
    assert [i["id"] for i in pending] == [second["id"]]

    revoked = client.post(f"{url}/{second['id']}/revoke", headers=owner.headers)
    assert revoked.status_code == 200 and revoked.json()["revoked_at"]
    assert first["id"] != second["id"]


def test_remove_member_and_leave(client, factory, db):
    owner = factory.account()
    admin = factory.member(owner.tenant, role="admin")
    accountant = factory.member(owner.tenant, role="accountant")
    base = f"/tenants/{owner.tenant.id}/members"

    assert client.delete(f"{base}/{owner.membership.id}", headers=admin.headers).status_code == 403
    assert client.delete(f"{base}/{owner.membership.id}", headers=owner.headers).status_code == 409
    assert client.delete(f"{base}/{accountant.membership.id}", headers=admin.headers).status_code == 204
    # Sair da organizacao
    assert client.delete(f"{base}/{admin.membership.id}", headers=admin.headers).status_code == 204
    remaining = db.scalars(select(Membership).where(Membership.tenant_id == owner.tenant.id)).all()
    assert [m.id for m in remaining] == [owner.membership.id]
