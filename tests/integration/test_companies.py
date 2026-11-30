import pytest

from tests.integration.helpers import auth_headers, make_cnpj


def company_payload(tenant_id, **overrides):
    data = {
        "tenant_id": str(tenant_id),
        "legal_name": "Cliente Novo LTDA",
        "trade_name": "Cliente Novo",
        "cnpj": make_cnpj(),
    }
    data.update(overrides)
    return data


# ---------- criacao ----------

@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owner_and_admin_create_company(client, factory, role):
    account = factory.account(role=role)

    response = client.post(
        "/companies/",
        headers=account.headers,
        json=company_payload(account.tenant.id),
    )

    assert response.status_code == 201
    assert response.json()["tenant_id"] == str(account.tenant.id)


def test_accountant_cannot_create_company(client, factory):
    account = factory.account(role="accountant")

    response = client.post(
        "/companies/",
        headers=account.headers,
        json=company_payload(account.tenant.id),
    )

    assert response.status_code == 403


def test_cannot_create_company_in_another_tenant(client, factory):
    mine = factory.account()
    other = factory.account()

    response = client.post(
        "/companies/",
        headers=mine.headers,
        json=company_payload(other.tenant.id),
    )

    assert response.status_code == 404


def test_cannot_create_company_in_inactive_tenant(client, factory):
    tenant = factory.tenant(is_active=False)
    user = factory.user()
    factory.membership(tenant, user)

    response = client.post(
        "/companies/",
        headers=auth_headers(user),
        json=company_payload(tenant.id),
    )

    assert response.status_code == 404


def test_duplicate_cnpj_in_same_tenant(client, factory):
    account = factory.account()

    response = client.post(
        "/companies/",
        headers=account.headers,
        json=company_payload(account.tenant.id, cnpj=account.company.cnpj),
    )

    assert response.status_code == 409


def test_same_cnpj_allowed_in_different_tenants(client, factory):
    mine = factory.account()
    other = factory.account()

    response = client.post(
        "/companies/",
        headers=mine.headers,
        json=company_payload(mine.tenant.id, cnpj=other.company.cnpj),
    )

    assert response.status_code == 201


def test_invalid_cnpj(client, factory):
    account = factory.account()

    response = client.post(
        "/companies/",
        headers=account.headers,
        json=company_payload(account.tenant.id, cnpj="12345678000100"),
    )

    assert response.status_code == 422


# ---------- leitura ----------

def test_list_shows_only_own_tenant_companies(client, factory):
    mine = factory.account()
    second = factory.company(mine.tenant)
    other = factory.account()

    response = client.get("/companies/", headers=mine.headers)

    ids = {item["id"] for item in response.json()}
    assert ids == {str(mine.company.id), str(second.id)}
    assert str(other.company.id) not in ids


def test_user_in_two_tenants_sees_both(client, factory):
    first = factory.account()
    second = factory.account()
    factory.membership(second.tenant, first.user, role="accountant")

    response = client.get("/companies/", headers=first.headers)

    ids = {item["id"] for item in response.json()}
    assert ids == {str(first.company.id), str(second.company.id)}


def test_list_hides_companies_of_inactive_tenant(client, factory, db):
    account = factory.account()
    account.tenant.is_active = False
    db.flush()

    assert client.get("/companies/", headers=account.headers).json() == []


def test_get_company_of_another_tenant_is_not_found(client, factory):
    mine = factory.account()
    other = factory.account()

    response = client.get(
        f"/companies/{other.company.id}",
        headers=mine.headers,
    )

    assert response.status_code == 404


def test_companies_require_authentication(client):
    assert client.get("/companies/").status_code == 401


# ---------- alteracao ----------

def test_owner_updates_company(client, factory):
    account = factory.account()

    response = client.patch(
        f"/companies/{account.company.id}",
        headers=account.headers,
        json={"trade_name": "  Nome Fantasia  "},
    )

    assert response.status_code == 200
    assert response.json()["trade_name"] == "Nome Fantasia"


def test_accountant_cannot_update_company(client, factory):
    account = factory.account(role="accountant")

    response = client.patch(
        f"/companies/{account.company.id}",
        headers=account.headers,
        json={"trade_name": "Outro"},
    )

    assert response.status_code == 403


def test_cannot_update_company_of_another_tenant(client, factory):
    mine = factory.account()
    other = factory.account()

    response = client.patch(
        f"/companies/{other.company.id}",
        headers=mine.headers,
        json={"trade_name": "Invadido"},
    )

    assert response.status_code == 404


def test_update_to_existing_cnpj_conflicts(client, factory):
    account = factory.account()
    second = factory.company(account.tenant)

    response = client.patch(
        f"/companies/{second.id}",
        headers=account.headers,
        json={"cnpj": account.company.cnpj},
    )

    assert response.status_code == 409


def test_update_requires_some_field(client, factory):
    account = factory.account()

    response = client.patch(
        f"/companies/{account.company.id}",
        headers=account.headers,
        json={},
    )

    assert response.status_code == 422


# ---------- desativacao ----------

def test_deactivate_company_blocks_its_documents(client, factory):
    account = factory.account()

    response = client.patch(
        f"/companies/{account.company.id}/deactivate",
        headers=account.headers,
    )
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    again = client.patch(
        f"/companies/{account.company.id}/deactivate",
        headers=account.headers,
    )
    assert again.status_code == 409

    documents = client.get("/documents/", headers=account.company_headers())
    assert documents.status_code == 404


def test_accountant_cannot_deactivate_company(client, factory):
    account = factory.account(role="accountant")

    response = client.patch(
        f"/companies/{account.company.id}/deactivate",
        headers=account.headers,
    )

    assert response.status_code == 403
