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
