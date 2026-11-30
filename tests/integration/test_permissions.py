"""Regras de app/permissions.py aplicadas de ponta a ponta."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Membership
from app.permissions import Role, has_role
from tests.integration.helpers import csv_bytes, upload, upload_and_process


@pytest.fixture
def office(factory):
    """Escritorio com duas empresas clientes."""
    owner = factory.account()
    second = factory.company(owner.tenant)
    return owner, owner.company, second


# ---------- accountant restrito ----------

def test_restricted_accountant_lists_only_assigned_companies(client, factory, office):
    owner, company_a, company_b = office
    accountant = factory.member(owner.tenant, companies=[company_a])

    listed = client.get("/companies/", headers=accountant.headers).json()
    me = client.get("/auth/me", headers=accountant.headers).json()

    assert [c["id"] for c in listed] == [str(company_a.id)]
    assert [c["id"] for c in me["memberships"][0]["companies"]] == [
        str(company_a.id)
    ]


def test_restricted_accountant_cannot_open_unassigned_company(client, factory, office):
    owner, company_a, company_b = office
    accountant = factory.member(owner.tenant, companies=[company_a])

    assert client.get(
        f"/companies/{company_a.id}", headers=accountant.headers
    ).status_code == 200
    assert client.get(
        f"/companies/{company_b.id}", headers=accountant.headers
    ).status_code == 404


def test_restricted_accountant_is_blocked_on_every_company_endpoint(
    client, factory, office
):
    owner, company_a, company_b = office
    accountant = factory.member(owner.tenant, companies=[company_a])

    # Dados reais na empresa B criados pelo owner.
    bank = upload_and_process(
        client, owner, [("2026-11-01", "Pix", "10.00")], company=company_b
    )
    accounting = upload_and_process(
        client, owner, [("2026-11-01", "Recebimento", "10.00")],
        source="accounting", company=company_b,
    )
    reconciliation = client.post(
        "/reconciliations/",
        headers=owner.company_headers(company_b),
        json={"bank_document_id": bank, "accounting_document_id": accounting},
    ).json()["id"]

    headers_b = accountant.company_headers(company_b)

    assert client.get("/documents/", headers=headers_b).status_code == 404
    assert upload(
        client, accountant, csv_bytes([("2026-11-02", "x", "1.00")]),
        company=company_b,
    ).status_code == 404
    assert client.get(
        f"/documents/{bank}/download", headers=headers_b
    ).status_code == 404
    assert client.post(
        f"/documents/{bank}/process", headers=headers_b
    ).status_code == 404
    assert client.get("/transactions/", headers=headers_b).status_code == 404
    assert client.post(
        "/reconciliations/",
        headers=headers_b,
        json={"bank_document_id": bank, "accounting_document_id": accounting},
    ).status_code == 404
    assert client.get(
        f"/reconciliations/{reconciliation}/matches", headers=headers_b
    ).status_code == 404


def test_restricted_accountant_works_normally_on_assigned_company(
    client, factory, office
):
    owner, company_a, _ = office
    accountant = factory.member(owner.tenant, companies=[company_a])

    document = upload_and_process(
        client, accountant, [("2026-11-01", "Pix", "10.00")]
    )

    listed = client.get(
        "/documents/", headers=accountant.company_headers()
    ).json()
    assert [d["id"] for d in listed] == [document]


def test_accountant_without_assigned_companies_sees_nothing(client, factory, office):
    owner, company_a, _ = office
    accountant = factory.member(owner.tenant, companies=[])

    assert client.get("/companies/", headers=accountant.headers).json() == []
    assert client.get(
        "/documents/", headers=accountant.company_headers(company_a)
    ).status_code == 404


def test_accountant_with_all_companies_sees_everything(client, factory, office):
    owner, company_a, company_b = office
    accountant = factory.member(owner.tenant)

    ids = {c["id"] for c in client.get("/companies/", headers=accountant.headers).json()}

    assert ids == {str(company_a.id), str(company_b.id)}


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owner_and_admin_ignore_company_restriction(client, factory, office, role):
    owner, company_a, company_b = office
    # Mesmo com all_companies=False e sem empresas liberadas.
    member = factory.member(owner.tenant, role=role, companies=[])

    ids = {c["id"] for c in client.get("/companies/", headers=member.headers).json()}

    assert ids == {str(company_a.id), str(company_b.id)}


def test_restriction_in_one_tenant_does_not_leak_to_another(client, factory):
    first = factory.account()
    second = factory.account()
    # Mesmo usuario: owner na primeira, accountant restrito na segunda.
    factory.membership(second.tenant, first.user, role="accountant").all_companies = False
    factory.db.flush()

    ids = {c["id"] for c in client.get("/companies/", headers=first.headers).json()}

    assert ids == {str(first.company.id)}


# ---------- perfis ----------

def test_invalid_role_is_rejected_by_database(factory, db):
    tenant = factory.tenant()
    user = factory.user()

    with pytest.raises(IntegrityError) as error:
        with db.begin_nested():
            db.add(Membership(tenant_id=tenant.id, user_id=user.id, role="superuser"))
            db.flush()

    assert "ck_memberships_role" in str(error.value)


@pytest.mark.parametrize(
    "role,min_role,expected",
    [
        ("owner", Role.admin, True),
        ("admin", Role.admin, True),
        ("accountant", Role.admin, False),
        ("accountant", Role.accountant, True),
        ("desconhecido", Role.accountant, False),
    ],
)
def test_role_hierarchy(role, min_role, expected):
    assert has_role(role, min_role) is expected
