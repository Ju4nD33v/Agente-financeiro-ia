"""Contas a pagar e a receber (Modulo 5)."""

from datetime import date, timedelta

from app.services.financial import service
from tests.fixtures.documents import make_cnpj, nfe_xml
from tests.integration.helpers import csv_bytes, upload, upload_and_process


def create_entry(client, account, **data):
    payload = {"kind": "payable", "description": "Aluguel", "amount": "2500.00", "due_date": "2026-11-10"}
    payload.update(data)
    response = client.post("/financial/entries", headers=account.company_headers(), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_recurring_entry_creates_occurrences(client, factory):
    account = factory.account()
    entries = create_entry(client, account, due_date="2026-01-31", recurrence="monthly", occurrences=3)

    assert [e["due_date"] for e in entries] == ["2026-01-31", "2026-02-28", "2026-03-31"]
    assert len({e["recurrence_group_id"] for e in entries}) == 1
    assert entries[0]["installment_number"] == "1/3"


def test_overdue_filter_and_summary(client, factory, monkeypatch):
    monkeypatch.setattr(service, "today", lambda: date(2026, 11, 20))
    account = factory.account()
    create_entry(client, account, due_date="2026-11-01")  # vencida
    create_entry(client, account, due_date="2026-11-25", amount="100.00")  # vence em 5 dias
    create_entry(client, account, kind="receivable", due_date="2026-11-05", amount="1000.00")

    overdue = client.get("/financial/entries", headers=account.company_headers(), params={"status": "overdue"}).json()
    assert len(overdue) == 2 and all(e["overdue"] for e in overdue)
    assert overdue[0]["days_late"] == 19

    upcoming = client.get("/financial/upcoming", headers=account.company_headers(), params={"days": 7}).json()
    assert [e["amount"] for e in upcoming] == ["100.00"]

    summary = client.get("/financial/summary", headers=account.company_headers()).json()
    assert summary["payable"]["overdue_amount"] == "2500.00"
    assert summary["payable"]["due_soon_count"] == 1
    assert summary["receivable"]["delinquency_rate"] == "100.00"
    assert len(summary["alerts"]) == 3


def test_bank_payment_is_suggested_confirmed_and_reversed(client, factory):
    account = factory.account()
    supplier = make_cnpj()
    counterparty = client.post(
        "/financial/counterparties", headers=account.company_headers(),
        json={"name": "ACME LTDA", "document": supplier, "kind": "supplier"},
    ).json()
    entry = create_entry(client, account, counterparty_id=counterparty["id"], description="NF 123 ACME")[0]

    upload_and_process(client, account, [("2026-11-12", f"PIX ENVIADO ACME {supplier}", "-2500.00"),
                                         ("2026-11-12", "TARIFA", "-2500.00")])
    # A tarifa tem o mesmo valor mas nao tem relacao com a ACME: a sugestao usa o CNPJ.
    suggestions = client.post("/financial/settlements/suggest", headers=account.company_headers()).json()
    assert len(suggestions) == 1
    [suggestion] = suggestions
    assert "mesmo CPF/CNPJ" in suggestion["explanation"]
    assert "2 dia(s) após o vencimento" in suggestion["explanation"]

    # Rodar de novo nao duplica a sugestao pendente.
    assert client.post("/financial/settlements/suggest", headers=account.company_headers()).json() == []

    confirmed = client.post(f"/financial/settlements/{suggestion['id']}/confirm", headers=account.company_headers())
    assert confirmed.json()["status"] == "confirmed"
    paid = client.get(f"/financial/entries/{entry['id']}", headers=account.company_headers()).json()
    assert paid["status"] == "paid" and paid["paid_late"] and paid["days_late"] == 2

    reversed_ = client.post(f"/financial/settlements/{suggestion['id']}/reverse", headers=account.company_headers())
    assert reversed_.status_code == 200
    reopened = client.get(f"/financial/entries/{entry['id']}", headers=account.company_headers()).json()
    assert reopened["status"] == "open" and reopened["paid_amount"] == "0.00"


def test_partial_manual_settlement(client, factory):
    account = factory.account()
    entry = create_entry(client, account, kind="receivable", amount="1000.00")[0]

    response = client.post(
        f"/financial/entries/{entry['id']}/settle", headers=account.company_headers(),
        json={"amount": "400.00", "settled_at": "2026-11-09"},
    )
    assert response.status_code == 201

    partial = client.get(f"/financial/entries/{entry['id']}", headers=account.company_headers()).json()
    assert partial["status"] == "partial" and partial["open_balance"] == "600.00"

    too_much = client.post(
        f"/financial/entries/{entry['id']}/settle", headers=account.company_headers(),
        json={"amount": "700.00", "settled_at": "2026-11-10"},
    )
    assert too_much.status_code == 422


def test_inbound_nfe_generates_payable_installments(client, factory):
    account = factory.account()
    supplier = make_cnpj()
    document_id = upload(client, account, nfe_xml(supplier, account.company.cnpj), filename="n.xml", source="fiscal").json()["id"]
    client.post(f"/documents/{document_id}/process", headers=account.company_headers())
    fiscal_id = client.get("/fiscal/documents", headers=account.company_headers()).json()[0]["id"]

    response = client.post(f"/financial/entries/from-fiscal-document/{fiscal_id}", headers=account.company_headers())
    assert response.status_code == 201
    [entry] = response.json()
    assert entry["kind"] == "payable"
    assert entry["due_date"] == "2026-12-03"
    assert entry["counterparty_name"] == "ACME LTDA"

    again = client.post(f"/financial/entries/from-fiscal-document/{fiscal_id}", headers=account.company_headers())
    assert again.status_code == 409

    suppliers = client.get("/financial/counterparties", headers=account.company_headers()).json()
    assert suppliers[0]["document"] == supplier


def test_boleto_document_generates_payable(client, factory, db):
    from app.models import Document

    account = factory.account()
    document_id = upload(client, account, csv_bytes([("2026-11-01", "x", "1.00")]), source="fiscal").json()["id"]
    document = db.get(Document, __import__("uuid").UUID(document_id))
    document.status = __import__("app.models", fromlist=["DocumentStatus"]).DocumentStatus.extracted
    document.document_type = "boleto"
    document.extracted_data = {"fields": {"amount": "1234.56", "due_date": "2026-12-10", "digitable_line": "3419"}}
    db.flush()

    response = client.post(f"/financial/entries/from-document/{document_id}", headers=account.company_headers(),
                           json={"kind": "payable"})
    assert response.status_code == 201, response.text
    assert response.json()["amount"] == "1234.56"
    assert response.json()["notes"] == "Linha digitável: 3419"


def test_recurring_expenses_detected(client, factory, monkeypatch):
    monkeypatch.setattr(service, "today", lambda: date(2026, 11, 20))
    account = factory.account()
    upload_and_process(client, account, [
        ("2026-08-05", "DEBITO AUTOMATICO INTERNET FIBRA", "-199.90"),
        ("2026-09-05", "DEBITO AUTOMATICO INTERNET FIBRA", "-199.90"),
        ("2026-10-06", "DEBITO AUTOMATICO INTERNET FIBRA", "-209.90"),
        ("2026-10-07", "COMPRA UNICA", "-50.00"),
    ])

    found = client.get("/financial/recurring-expenses", headers=account.company_headers()).json()

    assert len(found) == 1
    assert found[0]["months"] == 3
    assert found[0]["typical_day"] == 5


def test_financial_data_isolated_between_companies(client, factory):
    first, second = factory.account(), factory.account()
    entry = create_entry(client, first)[0]

    assert client.get(f"/financial/entries/{entry['id']}", headers=second.company_headers()).status_code == 404
    assert client.get("/financial/entries", headers=second.company_headers()).json() == []


def test_edit_entry_validates_required_fields_and_allows_clearing_optional(client, factory):
    account = factory.account()
    entry = create_entry(client, account, category="Serviços")[0]
    path = "/financial/entries/" + entry["id"]
    for field in ("amount", "due_date", "description"):
        response = client.patch(path, headers=account.company_headers(), json={field: None})
        assert response.status_code == 422
    response = client.patch(path, headers=account.company_headers(), json={"category": None, "amount": "321.99"})
    assert response.status_code == 200
    assert response.json()["category"] is None
    assert response.json()["amount"] == "321.99"
    cancelled = client.post(path + "/cancel", headers=account.company_headers())
    assert cancelled.status_code == 200
    assert cancelled.json()["open_balance"] == "0.00"
    assert cancelled.json()["amount"] == "321.99"


def test_counterparty_update_and_reject_suggested_settlement(client, factory):
    account = factory.account()
    headers = account.company_headers()
    supplier = make_cnpj()
    party = client.post("/financial/counterparties", headers=headers,
                        json={"name": "ACME", "document": supplier, "kind": "supplier"}).json()
    path = "/financial/counterparties/" + party["id"]
    updated = client.patch(path, headers=headers, json={"name": "ACME LTDA"})
    assert updated.status_code == 200 and updated.json()["name"] == "ACME LTDA"
    other = factory.account()
    assert client.patch(path, headers=other.company_headers(), json={"name": "X"}).status_code == 422
    assert client.patch(path, headers=other.company_headers(), json={"name": "Outra empresa"}).status_code == 404
    entry = create_entry(client, account, counterparty_id=party["id"])[0]
    upload_and_process(client, account, [("2026-11-12", f"PIX ACME {supplier}", "-2500.00")])
    suggested = client.post("/financial/settlements/suggest", headers=headers).json()
    assert len(suggested) == 1
    found = client.get("/financial/settlements", headers=headers, params={"entry_id": entry["id"], "status": "suggested"})
    assert found.status_code == 200 and found.json()[0]["id"] == suggested[0]["id"]
    path = f"/financial/settlements/{suggested[0]['id']}/reject"
    rejected = client.post(path, headers=headers)
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert client.get("/financial/entries/" + entry["id"], headers=headers).json()["status"] == "open"
    assert client.get("/financial/settlements", headers=other.company_headers()).json() == []
