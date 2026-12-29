"""Motor de conciliacao v2: rerun, desfazer, manual 1:N, sinais e pendencias."""

from tests.integration.helpers import upload_and_process


def run(client, account, bank, accounting, **extra):
    return client.post(
        "/reconciliations/",
        headers=account.company_headers(),
        json={"bank_document_id": bank, "accounting_document_id": accounting, **extra},
    )


def matches(client, account, reconciliation_id, **params):
    return client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=account.company_headers(), params=params,
    ).json()


def test_one_payment_for_two_invoices_manual_match(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, [("2026-11-10", "PIX ACME", "-300.00")])
    accounting = upload_and_process(client, account, [
        ("2026-11-02", "NF 1 ACME", "-100.00"),
        ("2026-11-05", "NF 2 ACME", "-200.00"),
    ], source="accounting")
    body = run(client, account, bank, accounting).json()
    assert body["unmatched_transactions"] == 3

    found = matches(client, account, body["id"])
    bank_ids = [t["id"] for m in found for t in m["bank_transactions"]]
    accounting_ids = [t["id"] for m in found for t in m["accounting_transactions"]]

    response = client.post(
        f"/reconciliations/{body['id']}/manual-match",
        headers=account.company_headers(),
        json={"bank_transaction_ids": bank_ids, "accounting_transaction_ids": accounting_ids, "note": "Pagamento agrupado"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "manual"
    assert response.json()["rule"] == "manual_1_to_2"

    # Unmatched removidos; so sobra o manual.
    assert [m["status"] for m in matches(client, account, body["id"])] == ["manual"]

    open_items = client.get("/reconciliations/open-items", headers=account.company_headers()).json()
    assert open_items == []

    period = {"period_start": "2026-11-01", "period_end": "2026-11-30"}
    rec = client.get("/dashboard", headers=account.company_headers(), params=period).json()["reconciliation"]
    assert rec["bank_transactions"] == rec["reconciled"] == 1
    assert rec["pending"] == rec["divergent_transactions"] == 0
    assert rec["reconciliation_rate"] == "100.00"

    # Desfazer e refazer não pode deixar um resultado vazio na lista ou no resumo.
    path = f"/reconciliations/{body['id']}"
    headers = account.company_headers()
    assert client.post(f"{path}/matches/{response.json()['id']}/undo", headers=headers, json={}).status_code == 200
    rec = client.get("/dashboard", headers=headers, params=period).json()["reconciliation"]
    assert rec["reconciled"] == 0 and rec["pending"] == 1
    assert rec["reconciliation_rate"] == "0.00"
    again = client.post(path + "/manual-match", headers=headers, json={
        "bank_transaction_ids": bank_ids, "accounting_transaction_ids": accounting_ids,
    })
    assert again.status_code == 201
    assert [m["status"] for m in matches(client, account, body["id"])] == ["manual"]
    assert client.get("/reconciliations/", headers=headers).json()[0]["match_counts"] == {"manual": 1}


def test_manual_match_requires_equal_totals(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, [("2026-11-10", "PIX ACME", "-310.00")])
    accounting = upload_and_process(client, account, [("2026-11-02", "NF 1", "-300.00")], source="accounting")
    reconciliation = run(client, account, bank, accounting).json()["id"]
    found = matches(client, account, reconciliation)
    payload = {
        "bank_transaction_ids": [t["id"] for m in found for t in m["bank_transactions"]],
        "accounting_transaction_ids": [t["id"] for m in found for t in m["accounting_transactions"]],
    }
    url = f"/reconciliations/{reconciliation}/manual-match"

    assert client.post(url, headers=account.company_headers(), json=payload).status_code == 422
    accepted = client.post(url, headers=account.company_headers(),
                           json={**payload, "allow_difference": True, "note": "Juros de atraso"})
    assert accepted.status_code == 201


def test_undo_returns_transactions_and_rerun_reconciles_only_pending(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, [
        ("2026-11-03", "PAGAMENTO ACME", "-500.00"),
        ("2026-11-04", "TARIFA", "-9.90"),
    ])
    accounting = upload_and_process(client, account, [("2026-11-03", "Pagamento ACME", "-500.00")], source="accounting")
    first = run(client, account, bank, accounting).json()
    exact = matches(client, account, first["id"], status="exact")[0]

    undone = client.post(
        f"/reconciliations/{first['id']}/matches/{exact['id']}/undo",
        headers=account.company_headers(), json={"note": "Lançamento errado"},
    )
    assert undone.status_code == 200
    assert undone.json()["status"] == "rejected"

    # Desfazer de novo nao e permitido.
    again = client.post(f"/reconciliations/{first['id']}/matches/{exact['id']}/undo", headers=account.company_headers())
    assert again.status_code == 409

    second = run(client, account, bank, accounting, rerun=True)
    assert second.status_code == 201
    assert second.json()["exact_matches"] == 1
    assert second.json()["skipped_already_reconciled"] == 0


def test_inverted_accounting_sign_is_detected(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, [("2026-11-03", "PAGAMENTO ACME", "-500.00"), ("2026-11-04", "PIX CLIENTE", "800.00")])
    accounting = upload_and_process(client, account, [("2026-11-03", "Pagamento ACME", "500.00"), ("2026-11-04", "Recebimento cliente", "-800.00")], source="accounting")

    body = run(client, account, bank, accounting).json()

    assert body["accounting_sign"] == "inverted"
    assert body["exact_matches"] == 2


def test_identical_payments_on_both_sides_are_paired(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, [("2026-11-03", "PIX FUNC A", "-1000.00"), ("2026-11-03", "PIX FUNC B", "-1000.00")])
    accounting = upload_and_process(client, account, [("2026-11-03", "Salario B", "-1000.00"), ("2026-11-03", "Salario A", "-1000.00")], source="accounting")

    body = run(client, account, bank, accounting).json()

    assert body["exact_matches"] == 2
    assert body["duplicate_matches"] == 0


def test_viewer_cannot_run_or_review(client, factory):
    owner = factory.account()
    viewer = factory.member(owner.tenant, role="user", companies=[owner.company])
    bank = upload_and_process(client, owner, [("2026-11-03", "X", "-1.00")])
    accounting = upload_and_process(client, owner, [("2026-11-03", "Y", "-1.00")], source="accounting")

    assert run(client, viewer, bank, accounting).status_code == 403
    reconciliation = run(client, owner, bank, accounting).json()["id"]
    assert client.get(f"/reconciliations/{reconciliation}/matches", headers=viewer.company_headers()).status_code == 200
