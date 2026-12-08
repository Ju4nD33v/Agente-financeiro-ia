"""Processamento universal de documentos (Modulo 1) com banco real."""

import uuid
from decimal import Decimal

from app.models import FiscalDocument, Transaction
from tests.fixtures.documents import OFX_SGML, make_cnpj, nfe_xml, pdf_bytes, png_bytes, xlsx_bytes
from tests.integration.helpers import create_bank_account, upload


def process(client, account, document_id):
    return client.post(f"/documents/{document_id}/process", headers=account.company_headers())


def test_ofx_statement_imports_transactions_with_fitid(client, factory, db):
    account = factory.account()
    bank_account = create_bank_account(client, account, account_number="12345-6")
    response = client.post(
        "/documents/upload",
        headers=account.company_headers(),
        data={"source": "bank", "bank_account_id": bank_account["id"]},
        files={"file": ("extrato.ofx", OFX_SGML, "application/octet-stream")},
    )
    document_id = response.json()["id"]

    body = process(client, account, document_id).json()

    assert body["status"] == "extracted"
    assert body["document_type"] == "bank_statement"
    assert body["transactions_imported"] == 2
    assert body["issues"] == []
    rows = db.query(Transaction).filter(Transaction.document_id == uuid.UUID(document_id)).all()
    assert {t.external_id for t in rows} == {"A1", "A2"}


def test_ofx_with_other_account_is_flagged(client, factory):
    account = factory.account()
    bank_account = create_bank_account(client, account, account_number="99999-1")
    document_id = client.post(
        "/documents/upload",
        headers=account.company_headers(),
        data={"source": "bank", "bank_account_id": bank_account["id"]},
        files={"file": ("extrato.ofx", OFX_SGML, "application/octet-stream")},
    ).json()["id"]

    body = process(client, account, document_id).json()

    assert any("conta" in issue for issue in body["issues"])


def test_semicolon_csv_with_brazilian_formats(client, factory):
    account = factory.account()
    content = "Data;Histórico;Valor\n05/11/2026;Pagamento ACME;-2.500,00\n".encode()
    document_id = upload(client, account, content).json()["id"]

    body = process(client, account, document_id).json()

    assert body["transactions_imported"] == 1


def test_xlsx_ledger(client, factory):
    account = factory.account()
    content = xlsx_bytes([["Data", "Histórico", "Débito", "Crédito"], ["05/11/2026", "Aluguel", "3.000,00", None]])
    document_id = upload(client, account, content, filename="razao.xlsx", source="accounting").json()["id"]

    body = process(client, account, document_id).json()

    assert body["status"] == "extracted"
    assert body["transactions_imported"] == 1


def test_nfe_xml_creates_fiscal_document_with_direction(client, factory, db):
    account = factory.account()
    supplier = make_cnpj()
    content = nfe_xml(supplier, account.company.cnpj)
    document_id = upload(client, account, content, filename="nota.xml", source="fiscal").json()["id"]

    body = process(client, account, document_id).json()

    assert body["status"] == "extracted"
    assert body["document_type"] == "nfe"
    assert body["fiscal_documents_imported"] == 1
    fiscal = db.query(FiscalDocument).filter(FiscalDocument.document_id == uuid.UUID(document_id)).one()
    assert fiscal.direction == "inbound"
    assert fiscal.total_amount == Decimal("2500.00")
    assert fiscal.taxes["cbs"] == "22.50"

    fiscal_list = client.get("/fiscal/documents", headers=account.company_headers())
    assert fiscal_list.status_code == 200
    assert fiscal_list.json()[0]["access_key"] == fiscal.access_key


def test_same_nfe_twice_is_rejected(client, factory):
    account = factory.account()
    supplier = make_cnpj()
    first = upload(client, account, nfe_xml(supplier, account.company.cnpj), filename="a.xml", source="fiscal").json()["id"]
    assert process(client, account, first).status_code == 200

    # Mesmo conteudo fiscal, arquivo diferente (espacos a mais).
    second = upload(client, account, nfe_xml(supplier, account.company.cnpj) + b"\n", filename="b.xml", source="fiscal").json()["id"]
    response = process(client, account, second)

    assert response.status_code == 409
    assert "já foi importado" in response.json()["detail"]


def test_statement_sent_as_fiscal_is_rejected(client, factory):
    account = factory.account()
    document_id = upload(client, account, OFX_SGML, filename="e.ofx", source="fiscal").json()["id"]

    response = process(client, account, document_id)

    assert response.status_code == 422
    assert "source=bank" in response.json()["detail"]


def test_image_without_ai_goes_to_review_and_can_be_confirmed(client, factory, db):
    account = factory.account()
    document_id = upload(client, account, png_bytes(), filename="foto.png", source="bank").json()["id"]

    body = process(client, account, document_id).json()
    assert body["status"] == "review_required"
    assert "manualmente" in body["issues"][0]

    extraction = client.get(f"/documents/{document_id}/extraction", headers=account.company_headers()).json()
    assert extraction["pending_transactions"] == []

    confirmed = client.post(
        f"/documents/{document_id}/confirm",
        headers=account.company_headers(),
        json={"transactions": [
            {"transaction_date": "2026-11-05", "description": "PIX comprovante", "amount": "-350.00"},
        ]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["transactions_imported"] == 1

    detail = client.get(f"/documents/{document_id}", headers=account.company_headers()).json()
    assert detail["status"] == "extracted"
    assert detail["transactions_count"] == 1


def test_pdf_statement_needs_review_and_discard(client, factory):
    account = factory.account()
    content = pdf_bytes([
        "EXTRATO DE CONTA CORRENTE",
        "05/11/2026 PIX ENVIADO ACME LTDA -2.500,00",
        "06/11/2026 TED RECEBIDA CLIENTE 1.200,50",
    ])
    document_id = upload(client, account, content, filename="extrato.pdf").json()["id"]

    body = process(client, account, document_id).json()
    assert body["status"] == "review_required"

    extraction = client.get(f"/documents/{document_id}/extraction", headers=account.company_headers()).json()
    assert len(extraction["pending_transactions"]) == 2

    # Enquanto em revisao, nao reprocessa.
    assert process(client, account, document_id).status_code == 409

    discarded = client.post(f"/documents/{document_id}/discard-extraction", headers=account.company_headers())
    assert discarded.json()["status"] == "received"
    assert process(client, account, document_id).json()["status"] == "review_required"


def test_reimported_statement_is_flagged_as_duplicate(client, factory):
    account = factory.account()
    first = upload(client, account, b"data,descricao,valor\n2026-11-05,PIX A,-10.00\n2026-11-06,PIX B,20.00\n").json()["id"]
    process(client, account, first)
    second = upload(client, account, "data;descricao;valor\n05/11/2026;PIX A;-10,00\n06/11/2026;PIX B;20,00\n".encode()).json()["id"]

    body = process(client, account, second).json()

    assert any("duplicad" in issue for issue in body["issues"])


def test_user_role_reads_but_cannot_process(client, factory):
    owner = factory.account()
    viewer = factory.member(owner.tenant, role="user", companies=[owner.company])
    document_id = upload(client, owner, b"data,descricao,valor\n2026-11-05,PIX,-10.00\n").json()["id"]

    assert client.get("/documents/", headers=viewer.company_headers()).status_code == 200
    assert client.get(f"/documents/{document_id}", headers=viewer.company_headers()).status_code == 200
    assert process(client, viewer, document_id).status_code == 403
