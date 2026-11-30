"""Conta, periodo, listagem e historico (inclusive falhas) das conciliacoes."""

import uuid

from tests.integration.helpers import create_bank_account, csv_bytes


def upload_processed(client, account, rows, source="bank", **form):
    response = client.post(
        "/documents/upload",
        headers=account.company_headers(),
        data={"source": source, **form},
        files={"file": (f"{source}-{uuid.uuid4().hex[:6]}.csv", csv_bytes(rows), "text/csv")},
    )
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]
    assert client.post(
        f"/documents/{document_id}/process", headers=account.company_headers()
    ).status_code == 200
    return document_id


def reconcile(client, account, bank_id, accounting_id):
    return client.post(
        "/reconciliations/",
        headers=account.company_headers(),
        json={"bank_document_id": bank_id, "accounting_document_id": accounting_id},
    )


def month(client, account, month_number, bank_account=None):
    """Extrato + razao contabil de um mes, com um lancamento exato."""
    day = f"2026-{month_number:02d}-10"
    form = {"bank_account_id": bank_account["id"]} if bank_account else {}
    bank = upload_processed(
        client, account, [(day, f"PIX {uuid.uuid4().hex[:6]}", "50.00")], **form
    )
    accounting = upload_processed(
        client, account, [(day, f"Receita {uuid.uuid4().hex[:6]}", "50.00")],
        source="accounting",
    )
    return reconcile(client, account, bank, accounting).json()


def test_reconciliation_records_documents_account_and_period(client, factory):
    account = factory.account()
    bank_account = create_bank_account(client, account)
    bank = upload_processed(
        client, account,
        [("2026-11-03", "PIX A", "10.00"), ("2026-11-25", "PIX B", "20.00")],
        bank_account_id=bank_account["id"],
    )
    accounting = upload_processed(
        client, account,
        [("2026-11-01", "Receita sem par", "99.00"), ("2026-11-03", "Receita A", "10.00")],
        source="accounting",
    )

    created = reconcile(client, account, bank, accounting).json()

    assert created["bank_account_id"] == bank_account["id"]
    assert created["bank_document_id"] == bank
    assert created["accounting_document_id"] == accounting
    assert created["period_start"] == "2026-11-01"
    assert created["period_end"] == "2026-11-25"

    detail = client.get(
        f"/reconciliations/{created['id']}", headers=account.company_headers()
    ).json()
    assert detail["status"] == "completed"
    assert detail["created_by"] == str(account.user.id)
    # PIX A x Receita A exatos; PIX B e a receita sem par ficam sem correspondencia.
    assert detail["match_counts"] == {"exact": 1, "unmatched": 2}


def test_list_filters_by_account_status_and_period(client, factory):
    account = factory.account()
    main_account = create_bank_account(client, account)
    payroll_account = create_bank_account(client, account)
    october = month(client, account, 10, main_account)
    november = month(client, account, 11, main_account)
    payroll = month(client, account, 11, payroll_account)
    headers = account.company_headers()

    def ids(**params):
        response = client.get("/reconciliations/", headers=headers, params=params)
        assert response.status_code == 200
        return [item["id"] for item in response.json()]

    assert ids() == [payroll["id"], november["id"], october["id"]]
    assert ids(bank_account_id=main_account["id"]) == [november["id"], october["id"]]
    assert ids(period_from="2026-11-01", period_to="2026-11-30") == [
        payroll["id"], november["id"],
    ]
    assert ids(status="failed") == []
    assert ids(limit=1, offset=1) == [november["id"]]

    assert client.get(
        "/reconciliations/", headers=headers,
        params={"period_from": "2026-12-01", "period_to": "2026-11-01"},
    ).status_code == 422
    assert client.get(
        "/reconciliations/", headers=headers, params={"status": "qualquer"},
    ).status_code == 422


def test_list_and_detail_are_isolated(client, factory):
    mine = factory.account()
    other = factory.account()
    foreign = month(client, other, 11)

    assert client.get("/reconciliations/", headers=mine.company_headers()).json() == []
    assert client.get(
        f"/reconciliations/{foreign['id']}", headers=mine.company_headers()
    ).status_code == 404


def test_failed_execution_stays_in_history(client, factory, monkeypatch):
    """Corrige P3: o rollback apagava a propria execucao com falha."""

    account = factory.account()
    bank = upload_processed(client, account, [("2026-11-10", "PIX", "50.00")])
    accounting = upload_processed(
        client, account, [("2026-11-10", "Receita", "50.00")], source="accounting"
    )

    def broken(*args, **kwargs):
        raise RuntimeError("falha simulada no meio da conciliacao")

    monkeypatch.setattr("app.services.reconciliation_engine._save_match", broken)

    response = reconcile(client, account, bank, accounting)

    assert response.status_code == 500
    assert "falha simulada" not in response.text

    [failed] = client.get(
        "/reconciliations/", headers=account.company_headers(),
        params={"status": "failed"},
    ).json()
    assert failed["bank_document_id"] == bank
    assert failed["finished_at"] is not None
    assert failed["match_counts"] == {}

    logs = client.get(
        f"/tenants/{account.tenant.id}/audit-logs", headers=account.headers,
        params={"action": "reconciliation.failed"},
    ).json()
    assert [log["entity_id"] for log in logs] == [failed["id"]]
    assert logs[0]["details"] == {"error_type": "RuntimeError"}
