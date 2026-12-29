"""Integracoes: Receita Federal (CBS), Open Finance, NF-e, ERP (Modulos 3 e 8)."""

import json
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.models import Document, Integration, IntegrationLog, TaxRecord, Transaction
from app.services.integrations import registry
from tests.fixtures.documents import nfe_xml
from tests.integration.helpers import create_bank_account


def create(client, account, **data):
    payload = {"provider": "receita_federal_cbs", "name": "Receita", "config": {"sandbox": True}}
    payload.update(data)
    return client.post("/integrations", headers=account.company_headers(), json=payload)


def test_catalog_lists_all_connectors(client, factory):
    account = factory.account()
    providers = {p["provider"] for p in client.get("/integrations/providers", headers=account.company_headers()).json()}
    assert providers == {"receita_federal_cbs", "open_finance", "nfe", "nfse_nacional", "erp_generic"}


def test_credentials_are_encrypted_and_masked(client, factory, db):
    account = factory.account()
    response = create(client, account, credentials={"client_id": "abc-client", "client_secret": "super-secret-value"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["credentials"]["client_id"] == "abc-client"
    assert body["credentials"]["client_secret"].endswith("alue")
    assert "super-secret" not in json.dumps(body)

    stored = db.get(Integration, body["id"])
    assert "super-secret" not in stored.encrypted_credentials

    listed = client.get("/integrations", headers=account.company_headers()).json()
    assert "super-secret" not in json.dumps(listed)


@pytest.mark.parametrize("payload, message", [
    ({"provider": "inexistente"}, "desconhecido"),
    ({"config": {"client_secret": "x"}}, "credentials"),
    ({"credentials": {"campo": "x"}}, "desconhecidas"),
    ({"provider": "erp_generic", "config": {"sandbox": True}}, "demonstração"),
])
def test_invalid_payloads(client, factory, payload, message):
    account = factory.account()
    response = create(client, account, **payload)
    assert response.status_code == 422
    assert message in response.text


def test_only_admin_manages_integrations(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant, role="accountant")
    response = create(client, accountant.__class__(owner.tenant, accountant.user, owner.company))
    assert response.status_code == 403


def test_other_company_cannot_see_integration(client, factory):
    first = factory.account()
    second = factory.account()
    integration = create(client, first).json()
    response = client.get(f"/integrations/{integration['id']}", headers=second.company_headers())
    assert response.status_code == 404


def test_receita_sandbox_sync_is_incremental_and_logged(client, factory, db):
    account = factory.account()
    integration = create(client, account).json()

    tested = client.post(f"/integrations/{integration['id']}/test", headers=account.company_headers())
    assert tested.status_code == 200 and tested.json()["sandbox"] is True

    first = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert first.status_code == 200, first.text
    assert first.json()["created"] == 30  # 6 meses x 5 registros
    assert len(first.json()["details"]["periods"]) == 6

    again = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers()).json()
    assert again["created"] == 0 and again["updated"] == 0
    assert again["details"]["periods"] == [p for p in first.json()["details"]["periods"][-2:]]

    records = client.get("/tax/records", headers=account.company_headers(), params={"record_type": "debit"}).json()
    assert len(records) == 12
    assert all(r["tax"] == "cbs" for r in records)

    summary = client.get("/tax/cbs/summary", headers=account.company_headers()).json()
    assert "Não substituem" in summary["disclaimer"]
    assert len(summary["periods"]) == 6

    logs = client.get(f"/integrations/{integration['id']}/logs", headers=account.company_headers()).json()
    assert logs and all("?" not in (log["endpoint"] or "") for log in logs)

    open_debit = next(r for r in records if r["status"] == "open")
    guide = client.post("/tax/guides", headers=account.company_headers(), json={"debit_ids": [open_debit["id"]]})
    assert guide.status_code == 201, guide.text
    assert guide.json()["guide"]["record_type"] == "guide"
    assert guide.json()["guide"]["amount"] == open_debit["amount"]

    paid = next(r for r in records if r["status"] == "paid")
    refused = client.post("/tax/guides", headers=account.company_headers(), json={"debit_ids": [paid["id"]]})
    assert refused.status_code == 409


def test_receita_refused_credentials_mark_error(client, factory, db, monkeypatch):
    def handler(request):
        return httpx.Response(401, json={"erro": "invalid_client"})

    monkeypatch.setitem(registry.TEST_TRANSPORTS, "receita_federal_cbs", httpx.MockTransport(handler))
    account = factory.account()
    integration = create(client, account, config={},
                         credentials={"client_id": "x", "client_secret": "y"}).json()

    response = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert response.status_code == 502
    assert "recusadas" in response.json()["detail"]

    stored = client.get(f"/integrations/{integration['id']}", headers=account.company_headers()).json()
    assert stored["status"] == "error" and stored["last_sync_status"] == "failed"
    logs = db.scalars(select(IntegrationLog).where(IntegrationLog.integration_id == integration["id"])).all()
    assert len(logs) == 1 and logs[0].status_code == 401 and not logs[0].success


def test_missing_credentials_outside_sandbox(client, factory):
    account = factory.account()
    integration = create(client, account, config={}).json()
    response = client.post(f"/integrations/{integration['id']}/test", headers=account.company_headers())
    assert response.status_code == 502
    assert "Credenciais ausentes" in response.json()["detail"]


def open_finance_transport():
    transactions = [
        {"id": "tx-1", "date": "2026-11-03T00:00:00.000Z", "description": "PIX RECEBIDO CLIENTE", "amount": 1500.5},
        {"id": "tx-2", "date": "2026-11-04T00:00:00.000Z", "description": "BOLETO ENERGIA", "amount": -320.1},
    ]

    def handler(request):
        if request.url.path == "/auth":
            return httpx.Response(200, json={"apiKey": "k"})
        assert request.headers["X-API-KEY"] == "k"
        if request.url.path == "/accounts":
            return httpx.Response(200, json={"results": [{"id": "acc-1", "name": "Conta"}]})
        if request.url.path == "/transactions":
            return httpx.Response(200, json={"results": transactions, "totalPages": 1})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_open_finance_imports_bank_statement_without_duplicates(client, factory, db, monkeypatch):
    monkeypatch.setitem(registry.TEST_TRANSPORTS, "open_finance", open_finance_transport())
    account = factory.account()
    bank = create_bank_account(client, account)
    integration = create(
        client, account, provider="open_finance", name="Banco", config={},
        credentials={"client_id": "c", "client_secret": "s", "item_id": "item"},
        bank_account_id=bank["id"],
    ).json()

    first = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert first.status_code == 200, first.text
    assert first.json()["created"] == 2

    document = db.get(Document, first.json()["details"]["document_id"])
    assert document.source.value == "bank" and str(document.bank_account_id) == bank["id"]
    amounts = sorted(str(t.amount) for t in db.scalars(select(Transaction).where(Transaction.document_id == document.id)))
    assert amounts == ["-320.10", "1500.50"]

    second = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers()).json()
    assert second["created"] == 0 and second["skipped"] == 2
    assert second["details"]["document_id"] is None


def test_open_finance_requires_bank_account(client, factory, monkeypatch):
    monkeypatch.setitem(registry.TEST_TRANSPORTS, "open_finance", open_finance_transport())
    account = factory.account()
    integration = create(client, account, provider="open_finance", name="Banco", config={},
                         credentials={"client_id": "c", "client_secret": "s", "item_id": "i"}).json()
    response = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert response.status_code == 502
    assert "conta bancária" in response.json()["detail"]


def test_nfe_provider_imports_xml_and_skips_duplicates(client, factory, db, monkeypatch):
    account = factory.account()
    xml = nfe_xml("11222333000181", account.company.cnpj).decode()

    def handler(request):
        cursor = request.url.params.get("desde")
        if cursor == "2":
            return httpx.Response(200, json={"itens": [], "cursor": "2"})
        return httpx.Response(200, json={"itens": [{"chave": "k1", "xml": xml}, {"chave": "k1b", "xml": xml}],
                                         "cursor": "2"})

    monkeypatch.setitem(registry.TEST_TRANSPORTS, "nfe", httpx.MockTransport(handler))
    integration = create(client, account, provider="nfe", name="Notas", config={"base_url": "https://provedor.test"},
                         credentials={"api_token": "t"}).json()

    result = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert result.status_code == 200, result.text
    assert result.json()["created"] == 1 and result.json()["skipped"] == 1

    fiscal = client.get("/fiscal/documents", headers=account.company_headers()).json()
    assert len(fiscal) == 1 and fiscal[0]["direction"] == "inbound"
    assert db.get(Integration, integration["id"]).sync_cursor == {"cursor": "2"}


def test_erp_imports_accounting_entries(client, factory, db, monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"itens": [
            {"codigo": 10, "data": "2026-11-05", "historico": "PAGTO FORNECEDOR", "valor": "-900.00"},
        ], "totalPaginas": 1})

    monkeypatch.setitem(registry.TEST_TRANSPORTS, "erp_generic", httpx.MockTransport(handler))
    account = factory.account()
    integration = create(client, account, provider="erp_generic", name="ERP",
                         config={"base_url": "https://erp.test"}, credentials={"api_token": "t"}).json()

    result = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers()).json()
    assert result["created"] == 1
    document = db.get(Document, result["details"]["document_id"])
    assert document.source.value == "accounting"


def test_deactivate_wipes_credentials(client, factory, db):
    account = factory.account()
    integration = create(client, account, credentials={"client_id": "a", "client_secret": "b"}).json()
    response = client.post(f"/integrations/{integration['id']}/deactivate", headers=account.company_headers())
    assert response.status_code == 200
    assert response.json()["status"] == "inactive" and response.json()["credentials"] == {}
    sync = client.post(f"/integrations/{integration['id']}/sync", headers=account.company_headers())
    assert sync.status_code == 409


def test_update_integration_preserves_secrets_and_restricts_access(client, factory):
    account = factory.account()
    created = create(client, account, credentials={"client_id": "teste", "client_secret": "secret-example"})
    assert created.status_code == 201
    path = "/integrations/" + created.json()["id"]
    response = client.patch(path, headers=account.company_headers(), json={"name": "Receita sandbox"})
    assert response.status_code == 200 and response.json()["name"] == "Receita sandbox"
    assert response.json()["credentials"] == created.json()["credentials"]
    viewer = factory.member(account.tenant, role="accountant")
    assert client.patch(path, headers=viewer.company_headers(account.company), json={"name": "X"}).status_code == 403
