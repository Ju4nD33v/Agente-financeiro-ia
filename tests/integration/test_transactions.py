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


def test_filters_summary_and_reconciled_flag(client, factory):
    from tests.integration.helpers import upload_and_process

    account = factory.account()
    headers = account.company_headers()
    bank = upload_and_process(client, account, [("2026-11-05", "VENDA CLIENTE", "1500.00"),
                                                ("2026-11-06", "ENERGIA", "-200.00")])
    accounting = upload_and_process(client, account, [("2026-11-05", "VENDA CLIENTE", "1500.00")], source="accounting")
    client.post("/reconciliations/", headers=headers, json={"bank_document_id": bank, "accounting_document_id": accounting})

    outs = client.get("/transactions/", headers=headers, params={"direction": "out"}).json()
    assert [t["description"] for t in outs] == ["ENERGIA"] and outs[0]["reconciled"] is False

    found = client.get("/transactions/", headers=headers, params={"q": "venda", "source": "bank"}).json()
    assert len(found) == 1 and found[0]["reconciled"] is True
    assert found[0]["source"] == "bank"

    pending = client.get("/transactions/", headers=headers, params={"reconciled": "false", "source": "bank"}).json()
    assert [t["description"] for t in pending] == ["ENERGIA"]

    summary = client.get("/transactions/summary", headers=headers).json()
    assert summary == {"inflow": "1500.00", "outflow": "200.00", "transactions": 2, "pending": 1}

    viewer = factory.member(account.tenant, role="user")
    assert client.get("/transactions/", headers=viewer.company_headers(account.company)).status_code == 200
