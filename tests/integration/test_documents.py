import uuid

import pytest

from app.models import Document, DocumentStatus, Transaction
from app.routes import documents as documents_routes
from app.validators import MAX_FILE_SIZE_BYTES
from tests.integration.helpers import csv_bytes, upload, upload_and_process


ROWS = [
    ("2026-11-01", "PIX recebido Cliente A", "1500.00"),
    ("2026-11-02", "Tarifa bancaria", "-12.90"),
]

PDF = b"%PDF-1.4\n%fake but valid header\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
OFX = b"OFXHEADER:100\nDATA:OFXSGML\n<OFX></OFX>"
XML = b"<?xml version='1.0'?><nfeProc></nfeProc>"


# ---------- upload ----------

def test_upload_csv_stores_file_and_registers_document(client, factory, db):
    account = factory.account()
    content = csv_bytes(ROWS)

    response = upload(client, account, content)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "received"
    assert body["source"] == "bank"
    assert body["size_bytes"] == len(content)

    document = db.get(Document, uuid.UUID(body["id"]))
    assert document.company_id == account.company.id
    assert documents_routes.storage.read(document.storage_path) == content


@pytest.mark.parametrize(
    "filename,content",
    [
        ("comprovante.pdf", PDF),
        ("foto.png", PNG),
        ("foto.jpg", JPG),
        ("extrato.ofx", OFX),
        ("nota.xml", XML),
    ],
)
def test_upload_accepts_planned_formats(client, factory, filename, content):
    account = factory.account()

    response = upload(client, account, content, filename=filename)

    assert response.status_code == 201


@pytest.mark.parametrize(
    "filename,content",
    [
        ("virus.exe", b"MZ\x90\x00"),
        ("falso.pdf", b"isto nao e pdf"),
        ("falso.png", b"isto nao e png"),
        ("quebrado.xml", b"<nfe><sem-fechar>"),
        ("vazio.csv", b""),
        ("binario.csv", b"data,valor\n\x00\x01\x02"),
    ],
)
def test_upload_rejects_invalid_files(client, factory, filename, content):
    account = factory.account()

    response = upload(client, account, content, filename=filename)

    assert response.status_code == 400


def test_upload_rejects_xml_entity_expansion(client, factory):
    account = factory.account()
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;">]><x>&b;</x>'
    )

    response = upload(client, account, bomb, filename="bomba.xml")

    assert response.status_code == 400


def test_upload_rejects_file_over_limit(client, factory):
    account = factory.account()
    content = b"data,descricao,valor\n" + b"a" * MAX_FILE_SIZE_BYTES

    response = upload(client, account, content)

    assert response.status_code == 413


def test_upload_requires_valid_source(client, factory):
    account = factory.account()

    response = upload(client, account, csv_bytes(ROWS), source="outro")

    assert response.status_code == 422


def test_same_file_twice_in_same_company_conflicts(client, factory):
    account = factory.account()
    content = csv_bytes(ROWS)

    first = upload(client, account, content)
    second = upload(client, account, content, filename="copia.csv")

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"]["existing_document_id"] == first.json()["id"]


def test_same_file_in_different_companies_is_allowed(client, factory):
    first = factory.account()
    second = factory.account()
    content = csv_bytes(ROWS)

    assert upload(client, first, content).status_code == 201
    assert upload(client, second, content).status_code == 201


def test_cannot_upload_to_company_of_another_tenant(client, factory):
    mine = factory.account()
    other = factory.account()

    response = upload(client, mine, csv_bytes(ROWS), company=other.company)

    assert response.status_code == 404


def test_upload_requires_company_header(client, factory):
    account = factory.account()

    response = client.post(
        "/documents/upload",
        headers=account.headers,
        data={"source": "bank"},
        files={"file": ("a.csv", csv_bytes(ROWS), "text/csv")},
    )

    assert response.status_code == 422


# ---------- listagem e download ----------

def test_list_shows_only_documents_of_selected_company(client, factory):
    account = factory.account()
    sibling = factory.company(account.tenant)
    other = factory.account()

    mine = upload(client, account, csv_bytes(ROWS)).json()["id"]
    upload(client, account, csv_bytes(ROWS[:1]), company=sibling)
    upload(client, other, csv_bytes(ROWS))

    response = client.get("/documents/", headers=account.company_headers())

    assert [item["id"] for item in response.json()] == [mine]


def test_list_documents_of_another_tenant_is_not_found(client, factory):
    mine = factory.account()
    other = factory.account()

    response = client.get(
        "/documents/",
        headers=mine.company_headers(other.company),
    )

    assert response.status_code == 404


def test_download_returns_original_file_as_attachment(client, factory):
    account = factory.account()
    content = csv_bytes(ROWS)
    document_id = upload(
        client, account, content, filename="extrato novembro.csv"
    ).json()["id"]

    response = client.get(
        f"/documents/{document_id}/download",
        headers=account.company_headers(),
    )

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-disposition"].startswith("attachment;")
    assert "extrato%20novembro.csv" in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_cannot_download_document_of_another_company(client, factory):
    mine = factory.account()
    other = factory.account()
    other_document = upload(client, other, csv_bytes(ROWS)).json()["id"]

    # Usando o cabecalho da propria empresa.
    with_my_company = client.get(
        f"/documents/{other_document}/download",
        headers=mine.company_headers(),
    )
    # Usando o cabecalho da empresa alheia.
    with_other_company = client.get(
        f"/documents/{other_document}/download",
        headers=mine.company_headers(other.company),
    )

    assert with_my_company.status_code == 404
    assert with_other_company.status_code == 404


# ---------- processamento ----------

def test_process_csv_creates_transactions(client, factory, db):
    account = factory.account()

    document_id = upload_and_process(client, account, ROWS)

    document = db.get(Document, uuid.UUID(document_id))
    assert document.status == DocumentStatus.extracted

    transactions = (
        db.query(Transaction)
        .filter(Transaction.document_id == document.id)
        .order_by(Transaction.row_number)
        .all()
    )
    assert [(str(t.amount), t.row_number) for t in transactions] == [
        ("1500.00", 2),
        ("-12.90", 3),
    ]


def test_process_twice_conflicts(client, factory):
    account = factory.account()
    document_id = upload_and_process(client, account, ROWS)

    again = client.post(
        f"/documents/{document_id}/process",
        headers=account.company_headers(),
    )

    assert again.status_code == 409


def test_process_corrupted_pdf_is_recorded_as_error(client, factory):
    account = factory.account()
    document_id = upload(client, account, PDF, filename="c.pdf").json()["id"]

    response = client.post(
        f"/documents/{document_id}/process",
        headers=account.company_headers(),
    )

    assert response.status_code == 422
    assert "PDF" in response.json()["detail"]


@pytest.mark.parametrize(
    "content,message",
    [
        (b"data;historico_x;total\n2026-11-01;x;1.00\n", "colunas"),
        (csv_bytes([("31/02/2026", "x", "1.00")]), "data inválida"),
        (csv_bytes([("2026-11-01", "x", "1.001")]), "valor financeiro"),
        (csv_bytes([("2026-11-01", "", "1.00")]), "campos obrigatórios"),
    ],
)
def test_process_invalid_csv_is_rejected_without_transactions(
    client, factory, db, content, message
):
    account = factory.account()
    document_id = upload(client, account, content).json()["id"]

    response = client.post(
        f"/documents/{document_id}/process",
        headers=account.company_headers(),
    )

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert (
        db.query(Transaction)
        .filter(Transaction.document_id == uuid.UUID(document_id))
        .count()
        == 0
    )


def test_failed_processing_marks_document_as_error(client, factory, db):
    account = factory.account()
    content = csv_bytes([("data-ruim", "x", "1.00")])
    document_id = upload(client, account, content).json()["id"]

    client.post(
        f"/documents/{document_id}/process",
        headers=account.company_headers(),
    )

    document = db.get(Document, uuid.UUID(document_id))
    db.refresh(document)
    assert document.status == DocumentStatus.error


def test_cannot_process_document_of_another_company(client, factory):
    mine = factory.account()
    other = factory.account()
    other_document = upload(client, other, csv_bytes(ROWS)).json()["id"]

    response = client.post(
        f"/documents/{other_document}/process",
        headers=mine.company_headers(),
    )

    assert response.status_code == 404


def test_remove_import_preserves_usage_and_allows_new_upload(client, factory, db):
    from app.services.billing import usage

    account = factory.account()
    doc = upload_and_process(client, account, ROWS)
    key = db.get(Document, uuid.UUID(doc)).storage_path
    path = "/documents/" + doc
    assert client.delete(path, headers=factory.account().company_headers()).status_code == 404
    assert client.delete(path, headers=account.company_headers()).status_code == 204
    assert usage(db, account.tenant.id)["documents_per_month"] == 1
    assert client.get(path, headers=account.company_headers()).status_code == 404
    assert client.get("/transactions/", headers=account.company_headers()).json() == []
    with pytest.raises(FileNotFoundError):
        documents_routes.storage.read(key)
    assert upload(client, account, csv_bytes(ROWS)).status_code == 201
    assert usage(db, account.tenant.id)["documents_per_month"] == 2


def test_accountant_cannot_remove_document(client, factory):
    account = factory.account(role="accountant")
    response = upload(client, account, csv_bytes(ROWS))
    assert response.status_code == 201
    path = "/documents/" + response.json()["id"]
    assert client.delete(path, headers=account.company_headers()).status_code == 403
    assert client.get(path, headers=account.company_headers()).status_code == 200


def test_cannot_remove_reconciled_file(client, factory):
    account = factory.account()
    bank = upload_and_process(client, account, ROWS)
    ledger = upload_and_process(client, account, ROWS[:1], source="accounting")
    response = client.post("/reconciliations/", headers=account.company_headers(),
                           json={"bank_document_id": bank, "accounting_document_id": ledger})
    assert response.status_code in (200, 201)
    for doc in [bank, ledger]:
        path = "/documents/" + doc
        assert client.delete(path, headers=account.company_headers()).status_code == 409
        assert client.get(path + "/download", headers=account.company_headers()).status_code == 200
