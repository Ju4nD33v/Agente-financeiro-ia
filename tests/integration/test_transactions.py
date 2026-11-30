from tests.integration.helpers import upload_and_process


BANK = [
    ("2026-11-01", "PIX recebido Cliente A", "1500.00"),
    ("2026-11-05", "Boleto fornecedor", "-320.00"),
    ("2026-11-10", "Tarifa bancaria", "-12.90"),
]


def test_lists_only_transactions_of_selected_company(client, factory):
    account = factory.account()
    other = factory.account()
    upload_and_process(client, account, BANK)
    upload_and_process(client, other, [("2026-11-01", "Outro", "99.00")])

    response = client.get("/transactions/", headers=account.company_headers())

    assert response.status_code == 200
    assert sorted(item["description"] for item in response.json()) == sorted(
        row[1] for row in BANK
    )


def test_filter_by_document_of_another_company_returns_nothing(client, factory):
    account = factory.account()
    other = factory.account()
    upload_and_process(client, account, BANK)
    other_document = upload_and_process(
        client, other, [("2026-11-01", "Outro", "99.00")]
    )

    response = client.get(
        "/transactions/",
        headers=account.company_headers(),
        params={"document_id": other_document},
    )

    assert response.json() == []


def test_transactions_of_another_tenant_company_are_not_found(client, factory):
    account = factory.account()
    other = factory.account()

    response = client.get(
        "/transactions/",
        headers=account.company_headers(other.company),
    )

    assert response.status_code == 404


def test_date_filters_and_order(client, factory):
    account = factory.account()
    upload_and_process(client, account, BANK)

    response = client.get(
        "/transactions/",
        headers=account.company_headers(),
        params={"date_from": "2026-11-02", "date_to": "2026-11-10"},
    )

    assert [item["transaction_date"] for item in response.json()] == [
        "2026-11-10",
        "2026-11-05",
    ]


def test_invalid_date_range(client, factory):
    account = factory.account()

    response = client.get(
        "/transactions/",
        headers=account.company_headers(),
        params={"date_from": "2026-11-10", "date_to": "2026-11-01"},
    )

    assert response.status_code == 422


def test_pagination(client, factory):
    account = factory.account()
    upload_and_process(client, account, BANK)
    headers = account.company_headers()

    first = client.get("/transactions/", headers=headers, params={"limit": 2})
    rest = client.get(
        "/transactions/", headers=headers, params={"limit": 2, "offset": 2}
    )

    assert len(first.json()) == 2
    assert len(rest.json()) == 1
    assert client.get(
        "/transactions/", headers=headers, params={"limit": 501}
    ).status_code == 422
