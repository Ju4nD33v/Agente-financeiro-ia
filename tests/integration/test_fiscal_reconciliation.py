"""Conciliacao fiscal e tributaria (Modulo 4)."""

from datetime import date
from decimal import Decimal

import pytest

from app.models import TaxRecord
from app.services.financial import service as financial
from tests.fixtures.documents import make_cnpj, nfe_xml
from tests.integration.helpers import upload, upload_and_process


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(financial, "today", lambda: date(2026, 12, 20))


def add_nfe(client, account, issuer, recipient, total):
    response = upload(client, account, nfe_xml(issuer, recipient, total=total), filename=f"{issuer}.xml", source="fiscal")
    assert response.status_code == 201, response.text
    processed = client.post(f"/documents/{response.json()['id']}/process", headers=account.company_headers())
    assert processed.status_code == 200, processed.text


def add_tax(db, account, **data):
    record = TaxRecord(tenant_id=account.tenant.id, company_id=account.company.id, tax="cbs", **data)
    db.add(record)
    db.flush()
    return record


def run(client, account, start="2026-11-01", end="2026-11-30"):
    response = client.post("/fiscal/reconciliations", headers=account.company_headers(),
                           json={"period_start": start, "period_end": end})
    assert response.status_code == 201, response.text
    return response.json()


def findings(client, account, **params):
    return client.get("/fiscal/findings", headers=account.company_headers(), params=params).json()


@pytest.fixture
def scenario(client, factory, db):
    account = factory.account()
    own = account.company.cnpj
    paid, divergent, unpaid, no_invoice, customer = (make_cnpj() for _ in range(5))

    add_nfe(client, account, paid, own, "1000.00")          # paga
    add_nfe(client, account, divergent, own, "500.00")      # paga com valor diferente
    add_nfe(client, account, unpaid, own, "700.00")         # sem pagamento
    add_nfe(client, account, own, customer, "2500.00")      # venda recebida (CBS 22,50)

    upload_and_process(client, account, [
        ("2026-11-10", "PAGAMENTO FORNECEDOR", "-1000.00"),
        ("2026-11-12", f"PIX ENVIADO {divergent}", "-480.00"),
        ("2026-11-15", f"PIX ENVIADO {no_invoice}", "-300.00"),
        ("2026-11-20", "TED RECEBIDA CLIENTE", "2500.00"),
    ])

    add_tax(db, account, record_type="debit", period=date(2026, 11, 1), external_id="D1",
            amount=Decimal("100.00"), due_date=date(2026, 12, 10), status="open")
    add_tax(db, account, record_type="payment", period=date(2026, 11, 1), external_id="P1",
            amount=Decimal("50.00"), payment_date=date(2026, 11, 20), status="paid")
    return account, {"divergent": divergent, "unpaid": unpaid, "no_invoice": no_invoice}


def test_fiscal_reconciliation_detects_each_case(client, scenario):
    account, parties = scenario
    result = run(client, account)

    assert result["summary"]["by_type"] == {
        "amount_mismatch": 1,
        "invoice_without_payment": 1,
        "payment_without_invoice": 1,
        "cbs_debit_overdue": 1,
        "cbs_payment_not_in_bank": 1,
        "cbs_document_divergence": 1,
    }
    items = {f["finding_type"]: f for f in findings(client, account)}
    assert items["amount_mismatch"]["difference"] == "-20.00"
    assert items["amount_mismatch"]["evidence"]["cnpj"] == parties["divergent"]
    assert items["invoice_without_payment"]["evidence"]["dias_em_atraso"] == 17
    assert items["payment_without_invoice"]["evidence"]["cnpj"] == parties["no_invoice"]
    assert items["cbs_document_divergence"]["difference"] == "77.50"
    # ordenadas por gravidade
    assert findings(client, account)[0]["severity"] == "high"


def test_rerun_does_not_duplicate_and_keeps_decisions(client, scenario):
    account, _ = scenario
    run(client, account)
    items = findings(client, account)
    target = next(f for f in items if f["finding_type"] == "payment_without_invoice")

    no_note = client.post(f"/fiscal/findings/{target['id']}/dismiss", headers=account.company_headers(), json={})
    assert no_note.status_code == 422
    dismissed = client.post(f"/fiscal/findings/{target['id']}/dismiss", headers=account.company_headers(),
                            json={"note": "Pagamento de reembolso, sem nota."})
    assert dismissed.status_code == 200 and dismissed.json()["status"] == "dismissed"

    second = run(client, account)
    assert second["summary"]["created"] == 0
    assert len(findings(client, account)) == len(items) - 1
    assert len(findings(client, account, status="all")) == len(items)

    reopened = client.post(f"/fiscal/findings/{target['id']}/reopen", headers=account.company_headers(), json={})
    assert reopened.json()["status"] == "open"


def test_finding_is_auto_resolved_when_payment_appears(client, scenario):
    account, parties = scenario
    run(client, account)
    upload_and_process(client, account, [("2026-12-05", f"PAGAMENTO {parties['unpaid']}", "-700.00")])

    result = run(client, account)
    assert "invoice_without_payment" not in result["summary"]["by_type"]
    assert result["summary"]["auto_resolved"] == 1
    resolved = findings(client, account, status="resolved")
    assert resolved[0]["finding_type"] == "invoice_without_payment"
    assert "automaticamente" in resolved[0]["resolution_note"]


def test_findings_are_isolated_and_viewer_cannot_run(client, scenario, factory):
    account, _ = scenario
    run(client, account)
    other = factory.account()
    assert findings(client, other) == []

    viewer = factory.member(account.tenant, role="user")
    headers = viewer.company_headers(account.company)
    assert client.get("/fiscal/findings", headers=headers).status_code == 200
    denied = client.post("/fiscal/reconciliations", headers=headers,
                         json={"period_start": "2026-11-01", "period_end": "2026-11-30"})
    assert denied.status_code == 403


def test_invalid_period(client, factory):
    account = factory.account()
    response = client.post("/fiscal/reconciliations", headers=account.company_headers(),
                           json={"period_start": "2026-11-30", "period_end": "2026-11-01"})
    assert response.status_code == 422


def test_fiscal_read_run_and_resolve(client, scenario, factory):
    account, _ = scenario
    headers = account.company_headers()
    result = run(client, account)
    history = client.get("/fiscal/reconciliations", headers=headers)
    assert history.status_code == 200 and history.json()[0]["id"] == result["id"]
    fiscal = client.get("/fiscal/documents", headers=headers).json()[0]
    path = "/fiscal/documents/" + fiscal["id"]
    detail = client.get(path, headers=headers)
    assert detail.status_code == 200 and detail.json()["id"] == fiscal["id"]
    other = factory.account()
    assert client.get(path, headers=other.company_headers()).status_code == 404
    finding = findings(client, account)[0]
    path = f"/fiscal/findings/{finding['id']}/resolve"
    resolved = client.post(path, headers=headers, json={"note": "Conferência manual"})
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    assert client.post(path, headers=other.company_headers(), json={}).status_code == 404
