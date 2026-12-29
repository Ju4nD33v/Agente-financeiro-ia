import uuid

from sqlalchemy import select

from app.models import Company, Membership, User
from tests.integration.helpers import legal_acceptance
from tests.integration.helpers import (
    PASSWORD,
    auth_headers,
    expired_token,
    make_cnpj,
)


def registration(**overrides):
    data = {
        **legal_acceptance(),
        "full_name": "Maria Contadora",
        "email": f"maria-{uuid.uuid4().hex[:8]}@example.com",
        "password": PASSWORD,
        "tenant_name": "Escritorio Modelo",
        "tenant_type": "accounting_office",
    }
    data.update(overrides)
    return data


# ---------- cadastro ----------

def test_register_accounting_office_creates_owner(client, db):
    response = client.post("/auth/register", json=registration())

    assert response.status_code == 201
    body = response.json()
    assert body["company"] is None

    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == uuid.UUID(body["user"]["id"])
        )
    )
    assert membership.role == "owner"
    assert str(membership.tenant_id) == body["tenant"]["id"]


def test_register_direct_company_returns_real_company_id(client, db):
    cnpj = make_cnpj()
    response = client.post(
        "/auth/register",
        json=registration(
            tenant_type="direct_company",
            company_legal_name="Empresa Direta LTDA",
            company_cnpj=f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}",
        ),
    )

    assert response.status_code == 201
    company = response.json()["company"]
    stored = db.get(Company, uuid.UUID(company["id"]))
    assert stored is not None
    assert stored.cnpj == cnpj


def test_register_does_not_store_plain_password(client, db):
    data = registration()
    client.post("/auth/register", json=data)

    user = db.scalar(select(User).where(User.email == data["email"]))
    assert user.hashed_password != PASSWORD
    assert user.hashed_password.startswith("$argon2")


def test_register_duplicate_email_is_rejected(client):
    data = registration()
    assert client.post("/auth/register", json=data).status_code == 201

    again = registration(email=data["email"].upper())
    assert client.post("/auth/register", json=again).status_code == 409


def test_register_direct_company_requires_valid_cnpj(client):
    response = client.post(
        "/auth/register",
        json=registration(
            tenant_type="direct_company",
            company_legal_name="Empresa LTDA",
            company_cnpj="11222333000100",
        ),
    )
    assert response.status_code == 422


def test_register_rejects_short_password(client):
    response = client.post("/auth/register", json=registration(password="curta"))
    assert response.status_code == 422


# ---------- login ----------

def test_login_returns_token_that_authenticates(client):
    data = registration()
    client.post("/auth/register", json=data)

    response = client.post(
        "/auth/login",
        json={"email": data["email"], "password": PASSWORD},
    )

    assert response.status_code == 200
    token = response.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == data["email"]


def test_login_wrong_password(client):
    data = registration()
    client.post("/auth/register", json=data)

    response = client.post(
        "/auth/login",
        json={"email": data["email"], "password": "SenhaErrada999"},
    )
    assert response.status_code == 401


def test_login_unknown_email_has_same_error_as_wrong_password(client):
    response = client.post(
        "/auth/login",
        json={"email": "ninguem@example.com", "password": PASSWORD},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Email ou senha incorretos."


def test_login_inactive_user(client, factory):
    user = factory.user(is_active=False)

    response = client.post(
        "/auth/login",
        json={"email": user.email, "password": PASSWORD},
    )
    assert response.status_code == 403


# ---------- token ----------

def test_me_without_token(client):
    assert client.get("/auth/me").status_code == 401


def test_me_with_garbage_token(client):
    response = client.get(
        "/auth/me",
        headers={"Authorization": "Bearer nao-e-um-jwt"},
    )
    assert response.status_code == 401


def test_me_with_expired_token(client, factory):
    user = factory.user()
    response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {expired_token(user)}"},
    )
    assert response.status_code == 401


def test_token_of_deactivated_user_stops_working(client, factory, db):
    user = factory.user()
    headers = auth_headers(user)
    assert client.get("/auth/me", headers=headers).status_code == 200

    user.is_active = False
    db.flush()

    assert client.get("/auth/me", headers=headers).status_code == 401


# ---------- /auth/me ----------

def test_me_lists_only_own_memberships_and_companies(client, factory):
    mine = factory.account()
    other = factory.account()

    body = client.get("/auth/me", headers=mine.headers).json()

    assert len(body["memberships"]) == 1
    membership = body["memberships"][0]
    assert membership["tenant_id"] == str(mine.tenant.id)
    assert membership["role"] == "owner"
    assert [c["id"] for c in membership["companies"]] == [str(mine.company.id)]
    assert str(other.company.id) not in str(body)


def test_me_hides_inactive_tenant(client, factory):
    user = factory.user()
    factory.membership(factory.tenant(is_active=False), user)

    body = client.get("/auth/me", headers=auth_headers(user)).json()
    assert body["memberships"] == []
