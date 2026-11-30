import pytest
from sqlalchemy import select

from app.models import AuditLog
from tests.integration.helpers import create_bank_account


def test_create_and_read_bank_account(client, factory):
    account = factory.account()

    created = create_bank_account(
        client, account, branch="1234-5", account_number="12.345-X", nickname=" Principal "
    )

    assert created["branch"] == "1234-5"
    assert created["account_number"] == "12345-X"
    assert created["nickname"] == "Principal"
    assert created["company_id"] == str(account.company.id)

    read = client.get(f"/bank-accounts/{created['id']}", headers=account.company_headers())
    assert read.status_code == 200
    assert read.json() == created


@pytest.mark.parametrize(
    "field,value",
    [
        ("bank_code", "34"),
        ("bank_code", "ABC"),
        ("branch", "12-345"),
        ("account_number", "conta"),
        ("account_type", "corrente"),
    ],
)
def test_invalid_fields(client, factory, field, value):
    account = factory.account()
    data = {"bank_code": "341", "branch": "0001", "account_number": "12345-6", field: value}

    response = client.post("/bank-accounts/", headers=account.company_headers(), json=data)

    assert response.status_code == 422


def test_duplicate_account_in_same_company(client, factory):
    account = factory.account()
    create_bank_account(client, account, account_number="99999-1")

    response = client.post(
        "/bank-accounts/",
        headers=account.company_headers(),
        json={"bank_code": "341", "branch": "0001", "account_number": "99999-1"},
    )

    assert response.status_code == 409


def test_same_account_in_another_company_is_allowed(client, factory):
    first = factory.account()
    second = factory.account()

    create_bank_account(client, first, account_number="77777-7")
    create_bank_account(client, second, account_number="77777-7")


def test_list_update_and_deactivate(client, factory):
    account = factory.account()
    headers = account.company_headers()
    kept = create_bank_account(client, account)
    closed = create_bank_account(client, account)

    updated = client.patch(
        f"/bank-accounts/{kept['id']}", headers=headers,
        json={"nickname": "Folha", "account_type": "payment"},
    )
    deactivated = client.patch(f"/bank-accounts/{closed['id']}/deactivate", headers=headers)
    again = client.patch(f"/bank-accounts/{closed['id']}/deactivate", headers=headers)

    assert updated.json()["nickname"] == "Folha"
    assert updated.json()["account_type"] == "payment"
    assert deactivated.json()["is_active"] is False
    assert again.status_code == 409

    active = client.get("/bank-accounts/", headers=headers).json()
    everything = client.get(
        "/bank-accounts/", headers=headers, params={"include_inactive": True}
    ).json()
    assert [a["id"] for a in active] == [kept["id"]]
    assert {a["id"] for a in everything} == {kept["id"], closed["id"]}


def test_identity_fields_cannot_be_changed(client, factory):
    account = factory.account()
    created = create_bank_account(client, account)

    response = client.patch(
        f"/bank-accounts/{created['id']}", headers=account.company_headers(),
        json={"account_number": "11111-1"},
    )

    # Campo desconhecido e ignorado; sem campo valido -> 422.
    assert response.status_code == 422


def test_accounts_are_isolated_between_companies(client, factory):
    mine = factory.account()
    sibling = factory.company(mine.tenant)
    other = factory.account()
    own = create_bank_account(client, mine)
    sibling_account = create_bank_account(client, mine, company=sibling)
    foreign = create_bank_account(client, other)

    listed = client.get("/bank-accounts/", headers=mine.company_headers()).json()

    assert [a["id"] for a in listed] == [own["id"]]
    for account_id in (sibling_account["id"], foreign["id"]):
        assert client.get(
            f"/bank-accounts/{account_id}", headers=mine.company_headers()
        ).status_code == 404
        assert client.patch(
            f"/bank-accounts/{account_id}/deactivate", headers=mine.company_headers()
        ).status_code == 404


def test_restricted_accountant_cannot_see_unassigned_company_accounts(client, factory):
    owner = factory.account()
    other_company = factory.company(owner.tenant)
    accountant = factory.member(owner.tenant, companies=[owner.company])
    create_bank_account(client, owner, company=other_company)

    response = client.get(
        "/bank-accounts/", headers=accountant.company_headers(other_company)
    )

    assert response.status_code == 404


def test_bank_account_changes_are_audited(client, factory, db):
    account = factory.account()
    created = create_bank_account(client, account)
    client.patch(
        f"/bank-accounts/{created['id']}", headers=account.company_headers(),
        json={"nickname": "Nova"},
    )
    client.patch(f"/bank-accounts/{created['id']}/deactivate", headers=account.company_headers())

    actions = db.scalars(
        select(AuditLog.action)
        .where(AuditLog.entity_type == "bank_account")
        .order_by(AuditLog.created_at)
    ).all()

    assert actions == [
        "bank_account.created", "bank_account.updated", "bank_account.deactivated",
    ]
