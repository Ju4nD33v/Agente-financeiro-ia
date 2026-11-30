import uuid


def members_url(tenant, membership=None):
    url = f"/tenants/{tenant.id}/members"
    return f"{url}/{membership.id}" if membership else url


# ---------- listagem ----------

def test_owner_lists_members_with_access(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant, companies=[owner.company])

    response = client.get(members_url(owner.tenant), headers=owner.headers)

    assert response.status_code == 200
    by_user = {m["user_id"]: m for m in response.json()}
    assert by_user[str(owner.user.id)]["role"] == "owner"
    assert by_user[str(accountant.user.id)] == {
        **by_user[str(accountant.user.id)],
        "role": "accountant",
        "all_companies": False,
        "company_ids": [str(owner.company.id)],
        "email": accountant.user.email,
    }


def test_accountant_cannot_list_members(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant)

    response = client.get(members_url(owner.tenant), headers=accountant.headers)

    assert response.status_code == 403


def test_outsider_cannot_list_members(client, factory):
    owner = factory.account()
    outsider = factory.account()

    response = client.get(members_url(owner.tenant), headers=outsider.headers)

    assert response.status_code == 404


# ---------- restricao de empresas ----------

def test_owner_restricts_accountant_and_it_takes_effect(client, factory):
    owner = factory.account()
    other_company = factory.company(owner.tenant)
    accountant = factory.member(owner.tenant)

    response = client.patch(
        members_url(owner.tenant, accountant.membership),
        headers=owner.headers,
        json={"all_companies": False, "company_ids": [str(owner.company.id)]},
    )

    assert response.status_code == 200
    assert response.json()["company_ids"] == [str(owner.company.id)]

    visible = client.get("/companies/", headers=accountant.headers).json()
    assert [c["id"] for c in visible] == [str(owner.company.id)]
    assert client.get(
        "/documents/", headers=accountant.company_headers(other_company)
    ).status_code == 404


def test_company_list_is_replaced(client, factory):
    owner = factory.account()
    second = factory.company(owner.tenant)
    accountant = factory.member(owner.tenant, companies=[owner.company])
    url = members_url(owner.tenant, accountant.membership)

    response = client.patch(
        url, headers=owner.headers, json={"company_ids": [str(second.id)]}
    )

    assert response.json()["company_ids"] == [str(second.id)]


def test_cannot_assign_company_from_another_tenant(client, factory):
    owner = factory.account()
    other = factory.account()
    accountant = factory.member(owner.tenant)

    response = client.patch(
        members_url(owner.tenant, accountant.membership),
        headers=owner.headers,
        json={"company_ids": [str(other.company.id)]},
    )

    assert response.status_code == 422


# ---------- perfis ----------

def test_admin_promotes_accountant_to_admin(client, factory):
    owner = factory.account()
    admin = factory.member(owner.tenant, role="admin")
    accountant = factory.member(owner.tenant)

    response = client.patch(
        members_url(owner.tenant, accountant.membership),
        headers=admin.headers,
        json={"role": "admin"},
    )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_admin_cannot_change_owner(client, factory):
    owner = factory.account()
    admin = factory.member(owner.tenant, role="admin")

    response = client.patch(
        members_url(owner.tenant, owner.membership),
        headers=admin.headers,
        json={"role": "accountant"},
    )

    assert response.status_code == 403


def test_admin_cannot_grant_owner(client, factory):
    owner = factory.account()
    admin = factory.member(owner.tenant, role="admin")

    response = client.patch(
        members_url(owner.tenant, admin.membership),
        headers=admin.headers,
        json={"role": "owner"},
    )

    assert response.status_code == 403


def test_accountant_cannot_change_members(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant)

    response = client.patch(
        members_url(owner.tenant, accountant.membership),
        headers=accountant.headers,
        json={"all_companies": True},
    )

    assert response.status_code == 403


def test_last_owner_cannot_be_demoted(client, factory):
    owner = factory.account()

    response = client.patch(
        members_url(owner.tenant, owner.membership),
        headers=owner.headers,
        json={"role": "admin"},
    )

    assert response.status_code == 409


def test_owner_can_step_down_when_another_owner_exists(client, factory):
    owner = factory.account()
    factory.member(owner.tenant, role="owner")

    response = client.patch(
        members_url(owner.tenant, owner.membership),
        headers=owner.headers,
        json={"role": "admin"},
    )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_cannot_update_member_of_another_tenant(client, factory):
    owner = factory.account()
    other = factory.account()
    other_member = factory.member(other.tenant)

    # Membro alheio usando a propria organizacao na URL.
    response = client.patch(
        members_url(owner.tenant, other_member.membership),
        headers=owner.headers,
        json={"all_companies": True},
    )
    assert response.status_code == 404

    # Organizacao alheia na URL.
    response = client.patch(
        members_url(other.tenant, other_member.membership),
        headers=owner.headers,
        json={"all_companies": True},
    )
    assert response.status_code == 404


def test_unknown_member(client, factory):
    owner = factory.account()

    response = client.patch(
        f"/tenants/{owner.tenant.id}/members/{uuid.uuid4()}",
        headers=owner.headers,
        json={"all_companies": True},
    )

    assert response.status_code == 404


def test_update_validation(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant)
    url = members_url(owner.tenant, accountant.membership)

    assert client.patch(url, headers=owner.headers, json={}).status_code == 422
    assert client.patch(
        url, headers=owner.headers, json={"role": "superuser"}
    ).status_code == 422
    assert client.patch(
        url, headers=owner.headers, json={"all_companies": None}
    ).status_code == 422
