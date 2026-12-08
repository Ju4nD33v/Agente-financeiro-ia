"""Conta bancaria, periodo e historico de processamento de documentos."""

import uuid

from tests.integration.helpers import create_bank_account, csv_bytes, upload


ROWS = [
    ("2026-11-03", "PIX recebido", "100.00"),
    ("2026-11-20", "Tarifa", "-9.90"),
]


def upload_with(client, account, rows=ROWS, **form):
    response = client.post(
        "/documents/upload",
        headers=account.company_headers(),
        data={"source": "bank", **{k: str(v) for k, v in form.items()}},
        files={"file": (f"x-{uuid.uuid4().hex[:6]}.csv", csv_bytes(rows), "text/csv")},
    )
    return response


def process(client, account, document_id):
    return client.post(
        f"/documents/{document_id}/process", headers=account.company_headers()
    )


# ---------- conta e periodo no envio ----------

def test_upload_statement_linked_to_bank_account_and_period(client, factory):
    account = factory.account()
    bank_account = create_bank_account(client, account)

    response = upload_with(
        client, account,
        bank_account_id=bank_account["id"],
        period_start="2026-11-01", period_end="2026-11-30",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["bank_account_id"] == bank_account["id"]
    assert body["period_start"] == "2026-11-01"
    assert body["period_end"] == "2026-11-30"


def test_bank_account_only_for_statements(client, factory):
    account = factory.account()
    bank_account = create_bank_account(client, account)

    response = client.post(
        "/documents/upload",
        headers=account.company_headers(),
        data={"source": "accounting", "bank_account_id": bank_account["id"]},
        files={"file": ("c.csv", csv_bytes(ROWS), "text/csv")},
    )

    assert response.status_code == 422


def test_bank_account_must_be_active_and_from_same_company(client, factory):
    account = factory.account()
    other = factory.account()
    foreign = create_bank_account(client, other)
    closed = create_bank_account(client, account)
    client.patch(f"/bank-accounts/{closed['id']}/deactivate", headers=account.company_headers())

    assert upload_with(client, account, bank_account_id=foreign["id"]).status_code == 422
    assert upload_with(client, account, bank_account_id=closed["id"]).status_code == 422
    assert upload_with(client, account, bank_account_id=uuid.uuid4()).status_code == 422


def test_inverted_period_is_rejected(client, factory):
    account = factory.account()

    response = upload_with(
        client, account, period_start="2026-11-30", period_end="2026-11-01"
    )

    assert response.status_code == 422


# ---------- processamento ----------

def test_success_fills_period_and_history(client, factory):
    account = factory.account()
    document_id = upload_with(client, account).json()["id"]

    response = process(client, account, document_id)

    assert response.status_code == 200
    assert response.json()["period_start"] == "2026-11-03"
    assert response.json()["period_end"] == "2026-11-20"

    detail = client.get(f"/documents/{document_id}", headers=account.company_headers()).json()
    assert detail["status"] == "extracted"
    assert detail["transactions_count"] == 2
    assert detail["processed_at"] is not None
    assert detail["processing_error"] is None

    [run] = client.get(
        f"/documents/{document_id}/processing-runs", headers=account.company_headers()
    ).json()
    assert run["status"] == "succeeded"
    assert run["parser"] == "csv_v2"
    assert run["transactions_imported"] == 2
    assert run["triggered_by"] == str(account.user.id)


def test_transactions_outside_declared_period_fail(client, factory):
    account = factory.account()
    document_id = upload_with(
        client, account, period_start="2026-11-01", period_end="2026-11-15"
    ).json()["id"]

    response = process(client, account, document_id)

    assert response.status_code == 422
    assert "posterior ao período informado" in response.json()["detail"]
    detail = client.get(f"/documents/{document_id}", headers=account.company_headers()).json()
    assert detail["status"] == "error"
    assert detail["transactions_count"] == 0


def test_failure_is_recorded_and_document_can_be_retried(client, factory):
    account = factory.account()
    bad = upload(client, account, csv_bytes([("33/11/2026", "x", "1.00")])).json()["id"]

    failed = process(client, account, bad)
    detail = client.get(f"/documents/{bad}", headers=account.company_headers()).json()

    assert failed.status_code == 422
    assert detail["status"] == "error"
    assert "data inválida" in detail["processing_error"]

    # Nova tentativa continua permitida (o arquivo nao mudou, entao falha de novo).
    assert process(client, account, bad).status_code == 422

    runs = client.get(
        f"/documents/{bad}/processing-runs", headers=account.company_headers()
    ).json()
    assert [r["status"] for r in runs] == ["failed", "failed"]
    assert all("data inválida" in r["error_message"] for r in runs)


def test_missing_stored_file_is_recorded_as_failure(client, factory):
    from app.routes import documents as documents_routes

    account = factory.account()
    document_id = upload_with(client, account).json()["id"]
    stored = client.get(f"/documents/{document_id}", headers=account.company_headers()).json()
    documents_routes.storage.delete(f"{account.company.id}/{document_id}.csv")

    response = process(client, account, document_id)

    assert response.status_code == 404
    assert stored["status"] == "received"
    detail = client.get(f"/documents/{document_id}", headers=account.company_headers()).json()
    assert detail["status"] == "error"
    assert "não encontrado" in detail["processing_error"]


def test_processing_failure_is_audited(client, factory):
    account = factory.account()
    bad = upload(client, account, csv_bytes([("2026-11-01", "x", "abc")])).json()["id"]
    process(client, account, bad)

    logs = client.get(
        f"/tenants/{account.tenant.id}/audit-logs",
        headers=account.headers,
        params={"action": "document.processing_failed"},
    ).json()

    assert [log["entity_id"] for log in logs] == [bad]
    assert "valor financeiro" in logs[0]["details"]["error"]


def test_document_detail_and_runs_are_isolated(client, factory):
    mine = factory.account()
    other = factory.account()
    foreign = upload_with(client, other).json()["id"]
    process(client, other, foreign)

    assert client.get(
        f"/documents/{foreign}", headers=mine.company_headers()
    ).status_code == 404
    assert client.get(
        f"/documents/{foreign}/processing-runs", headers=mine.company_headers()
    ).status_code == 404
