"""Painel de indicadores e relatorios PDF/Excel (Modulo 7)."""

import io
from datetime import date

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services.financial import service as financial
from tests.fixtures.documents import make_cnpj, nfe_xml
from tests.integration.helpers import upload, upload_and_process


PERIOD = {"period_start": "2026-11-01", "period_end": "2026-11-30"}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(financial, "today", lambda: date(2026, 11, 28))


@pytest.fixture
def populated(client, factory):
    account = factory.account()
    headers = account.company_headers()
    bank = upload_and_process(client, account, [("2026-11-05", "VENDA CLIENTE", "1500.00"),
                                                ("2026-11-06", "=CMD|' /C calc'!A0", "-200.00"),
                                                ("2026-10-06", "ALUGUEL", "-900.00")])
    accounting = upload_and_process(client, account, [("2026-11-05", "VENDA CLIENTE", "1500.00")], source="accounting")
    response = client.post("/reconciliations/", headers=headers,
                           json={"bank_document_id": bank, "accounting_document_id": accounting})
    assert response.status_code in (200, 201), response.text

    client.post("/financial/entries", headers=headers,
                json={"kind": "payable", "description": "Fornecedor X", "amount": "300.00", "due_date": "2026-11-10"})
    document = upload(client, account, nfe_xml(account.company.cnpj, make_cnpj()), filename="v.xml", source="fiscal")
    client.post(f"/documents/{document.json()['id']}/process", headers=headers)
    return account


def test_dashboard_indicators(client, populated):
    data = client.get("/dashboard", headers=populated.company_headers(), params=PERIOD).json()
    assert data["reconciliation"]["bank_transactions"] == 2
    assert data["reconciliation"]["reconciled"] == 1
    assert data["reconciliation"]["reconciliation_rate"] == "50.00"
    assert data["financial"]["payable"]["overdue_amount"] == "300.00"
    assert [m["month"] for m in data["cash_flow"]][-2:] == ["2026-10", "2026-11"]
    assert data["cash_flow"][-1] == {"month": "2026-11", "inflow": "1500.00", "outflow": "200.00", "net": "1300.00"}
    assert data["cash_flow"][-2]["outflow"] == "900.00"


@pytest.mark.parametrize("key", ["reconciliation", "divergences", "payments", "receipts",
                                 "fiscal_documents", "tax", "monthly"])
def test_every_report_in_every_format(client, populated, key):
    headers = populated.company_headers()
    as_json = client.get(f"/reports/{key}", headers=headers, params=PERIOD)
    assert as_json.status_code == 200, as_json.text
    assert as_json.json()["company"]["cnpj"] == populated.company.cnpj

    pdf = client.get(f"/reports/{key}", headers=headers, params={**PERIOD, "format": "pdf"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
    assert as_json.json()["title"].split()[0] in text

    xlsx = client.get(f"/reports/{key}", headers=headers, params={**PERIOD, "format": "xlsx"})
    assert xlsx.status_code == 200
    assert "attachment" in xlsx.headers["content-disposition"]
    workbook = load_workbook(io.BytesIO(xlsx.content))
    assert workbook["Resumo"]["A1"].value == as_json.json()["title"]


def test_reconciliation_report_content_and_formula_injection(client, populated):
    headers = populated.company_headers()
    report = client.get("/reports/reconciliation", headers=headers, params=PERIOD).json()
    summary = {item["label"]: item["value"] for item in report["summary"]}
    assert summary["Pendentes"] == 1
    pending = report["tables"][1]["rows"]
    assert pending[0][2] == "-200.00"

    xlsx = client.get("/reports/reconciliation", headers=headers, params={**PERIOD, "format": "xlsx"})
    sheet = load_workbook(io.BytesIO(xlsx.content)).worksheets[2]
    description = sheet["B2"].value
    assert description.startswith("'=")  # nunca vira formula


def test_fiscal_report_totals(client, populated):
    report = client.get("/reports/fiscal_documents", headers=populated.company_headers(), params=PERIOD).json()
    summary = {item["label"]: item["value"] for item in report["summary"]}
    assert summary["Saídas (vendas)"] == "2500.00"
    assert summary["CBS destacada nas saídas"] == "22.50"


def test_report_validation(client, factory):
    account = factory.account()
    headers = account.company_headers()
    assert client.get("/reports/inexistente", headers=headers).status_code == 404
    assert client.get("/reports/monthly", headers=headers,
                      params={"period_start": "2026-11-30", "period_end": "2026-11-01"}).status_code == 422
    assert client.get("/reports/monthly", headers=headers, params={"format": "doc"}).status_code == 422
    assert client.get("/reports/monthly", headers=headers, params={"format": "pdf"}).status_code == 200


def _reconcile(client, account, bank_rows, accounting_rows, company=None):
    bank = upload_and_process(client, account, bank_rows, company=company)
    accounting = upload_and_process(client, account, accounting_rows, source="accounting", company=company)
    headers = account.company_headers(company)
    response = client.post("/reconciliations/", headers=headers,
                           json={"bank_document_id": bank, "accounting_document_id": accounting})
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]
    matches = client.get(f"/reconciliations/{run_id}/matches", headers=headers)
    assert matches.status_code == 200
    return run_id, matches.json()


def _dashboard_rec(client, headers, period=PERIOD):
    response = client.get("/dashboard", headers=headers, params=period)
    assert response.status_code == 200, response.text
    rec = response.json()["reconciliation"]
    assert rec["reconciled"] + rec["pending"] == rec["bank_transactions"]
    assert 0 <= rec["divergent_transactions"] <= rec["pending"]
    return rec


def test_dashboard_monthly_transactions_and_global_review_queue(client, factory):
    account = factory.account()
    headers = account.company_headers()
    run_id, matches = _reconcile(
        client, account,
        [("2026-11-03", "VENDA CLIENTE ACME", "500.00"),
         ("2026-11-04", "ALUGUEL ESCRITORIO NOVEMBRO", "-2000.00"),
         ("2026-11-06", "ENERGIA ELETRICA CEMIG", "-350.00"),
         ("2026-11-08", "PIX RECEBIDO SEM IDENTIFICACAO", "77.00"),
         ("2026-10-15", "TARIFA CARTAO", "-30.00")],
        [("2026-11-03", "VENDA CLIENTE ACME", "500.00"),
         ("2026-11-05", "ALUGUEL ESCRITORIO NOVEMBRO", "-2000.00"),
         ("2026-11-06", "ENERGIA ELETRICA CEMIG", "-360.00"),
         ("2026-10-15", "TARIFA CARTAO", "-31.00")],
    )
    assert sorted(m["status"] for m in matches) == ["divergent", "divergent", "exact", "probable", "unmatched"]
    # A mesma organização pode ter outros clientes; eles não entram nos KPIs.
    other_company = factory.company(account.tenant)
    _reconcile(client, account, [("2026-11-05", "FORNECEDOR", "-300.00")],
               [("2026-11-05", "FORNECEDOR", "-350.00")], company=other_company)

    expected = {
        "bank_transactions": 4, "reconciled": 1, "pending": 3,
        "divergent_transactions": 1, "reconciliation_rate": "25.00",
        "pending_review": 3, "divergent": 2,
    }
    assert _dashboard_rec(client, headers) == expected

    # A situação exibida em Movimentações e nos relatórios usa a mesma definição.
    params = {"source": "bank", "date_from": PERIOD["period_start"], "date_to": PERIOD["period_end"]}
    pending = client.get("/transactions/", headers=headers, params={**params, "reconciled": "false"}).json()
    assert len(pending) == 3 and all(not t["reconciled"] for t in pending)
    assert client.get("/transactions/summary", headers=headers, params=params).json()["pending"] == 3
    report = client.get("/reports/reconciliation", headers=headers, params=PERIOD).json()
    summary = {item["label"]: item["value"] for item in report["summary"]}
    assert summary["Taxa de conciliação (%)"] == "25.00"
    assert summary["Pendentes"] == len(report["tables"][1]["rows"]) == 3
    assert summary["Transações com divergência"] == 1

    # Aprovação fecha o item; rejeição e desfazer voltam a deixá-lo pendente.
    probable = next(m for m in matches if m["status"] == "probable")
    divergent = next(m for m in matches if m["status"] == "divergent"
                     and m["bank_transactions"][0]["transaction_date"] == "2026-11-06")
    def review(match, action):
        response = client.post(f"/reconciliations/{run_id}/matches/{match['id']}/{action}", headers=headers)
        assert response.status_code == 200, response.text
    review(probable, "approve")
    assert _dashboard_rec(client, headers) == {**expected, "reconciled": 2, "pending": 2,
                                                "reconciliation_rate": "50.00", "pending_review": 2}
    review(divergent, "reject")
    after_reject = {**expected, "reconciled": 2, "pending": 2, "divergent_transactions": 0,
                    "reconciliation_rate": "50.00", "pending_review": 1, "divergent": 1}
    assert _dashboard_rec(client, headers) == after_reject
    review(probable, "undo")
    assert _dashboard_rec(client, headers) == {**after_reject, "reconciled": 1, "pending": 3,
                                                "reconciliation_rate": "25.00"}


def test_dashboard_full_month_with_older_divergence_and_empty_period(client, factory):
    account = factory.account(tenant_type="direct_company")
    headers = account.company_headers()
    _reconcile(client, account,
               [("2026-11-10", "VENDA", "150.00"), ("2026-10-10", "CARTAO", "100.00")],
               [("2026-11-10", "VENDA", "150.00"), ("2026-10-10", "CARTAO", "96.00")])
    assert _dashboard_rec(client, headers) == {
        "bank_transactions": 1, "reconciled": 1, "pending": 0, "divergent_transactions": 0,
        "reconciliation_rate": "100.00", "pending_review": 1, "divergent": 1,
    }
    assert _dashboard_rec(client, headers, {"period_start": "2026-09-01", "period_end": "2026-09-30"}) == {
        "bank_transactions": 0, "reconciled": 0, "pending": 0, "divergent_transactions": 0,
        "reconciliation_rate": None, "pending_review": 1, "divergent": 1,
    }


def test_dashboard_ai_suggestions_are_pending_until_approved(client, factory, suggested_run):
    account = factory.account()
    headers = account.company_headers()
    run_id, suggestions = suggested_run(account)
    assert _dashboard_rec(client, headers) == {
        "bank_transactions": 2, "reconciled": 0, "pending": 2, "divergent_transactions": 0,
        "reconciliation_rate": "0.00", "pending_review": 2, "divergent": 0,
    }
    assistant = client.post("/ai-agent/ask", headers=headers,
                            json={"question": "Mostre as transações não conciliadas"})
    assert assistant.status_code == 200
    assert "Há 4 transação(ões)" in assistant.json()["answer"]
    response = client.post(f"/reconciliations/{run_id}/matches/{suggestions[0]}/approve", headers=headers)
    assert response.status_code == 200
    assert _dashboard_rec(client, headers) == {
        "bank_transactions": 2, "reconciled": 1, "pending": 1, "divergent_transactions": 0,
        "reconciliation_rate": "50.00", "pending_review": 1, "divergent": 0,
    }


def test_list_reports_catalog(client, factory):
    account = factory.account()
    response = client.get("/reports", headers=account.company_headers())
    assert response.status_code == 200 and len(response.json()) >= 7
