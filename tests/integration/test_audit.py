import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models import AuditLog, ReconciliationMatch
from tests.integration.helpers import legal_acceptance
from tests.integration.helpers import PASSWORD, upload, csv_bytes, upload_and_process


def events(db, action=None, **filters):
    query = select(AuditLog).order_by(AuditLog.created_at)
    if action:
        query = query.where(AuditLog.action == action)
    for field, value in filters.items():
        query = query.where(getattr(AuditLog, field) == value)
    return db.scalars(query).all()


# ---------- autenticacao ----------

def test_register_is_audited(client, db):
    email = f"novo-{uuid.uuid4().hex[:8]}@example.com"
    body = client.post(
        "/auth/register",
        json={
            **legal_acceptance(),
            "full_name": "Novo Usuario",
            "email": email,
            "password": PASSWORD,
            "tenant_name": "Escritorio Novo",
            "tenant_type": "accounting_office",
        },
    ).json()

    [event] = events(db, "tenant.registered", entity_id=uuid.UUID(body["tenant"]["id"]))
    assert event.tenant_id == uuid.UUID(body["tenant"]["id"])
    assert event.actor_user_id == uuid.UUID(body["user"]["id"])
    assert event.ip_address == "testclient"


def test_login_success_and_failures_are_audited(client, factory, db):
    user = factory.user()
    inactive = factory.user(is_active=False)

    client.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    client.post("/auth/login", json={"email": user.email, "password": "Errada12345"})
    client.post("/auth/login", json={"email": "ninguem@example.com", "password": PASSWORD})
    client.post("/auth/login", json={"email": inactive.email, "password": PASSWORD})

    assert len(events(db, "auth.login_succeeded", actor_user_id=user.id)) == 1

    failures = {
        (e.details["email"], e.details["reason"])
        for e in events(db, "auth.login_failed")
    }
    assert (user.email, "invalid_credentials") in failures
    assert ("ninguem@example.com", "invalid_credentials") in failures
    assert (inactive.email, "inactive_user") in failures


# ---------- empresas e membros ----------

def test_company_lifecycle_is_audited(client, factory, db):
    owner = factory.account()

    created = client.post(
        "/companies/",
        headers=owner.headers,
        json={
            "tenant_id": str(owner.tenant.id),
            "legal_name": "Cliente Auditado LTDA",
            "cnpj": "11444777000161",
        },
    ).json()
    company_id = uuid.UUID(created["id"])

    client.patch(
        f"/companies/{company_id}",
        headers=owner.headers,
        json={"trade_name": "Auditado", "legal_name": "Cliente Auditado LTDA"},
    )
    client.patch(f"/companies/{company_id}/deactivate", headers=owner.headers)

    actions = [e.action for e in events(db, entity_id=company_id)]
    assert actions == ["company.created", "company.updated", "company.deactivated"]

    [update] = events(db, "company.updated", entity_id=company_id)
    # Somente o que mudou.
    assert update.details["changes"] == {"trade_name": {"from": None, "to": "Auditado"}}
    assert update.actor_user_id == owner.user.id
    assert update.tenant_id == owner.tenant.id


def test_failed_operation_leaves_no_audit_event(client, factory, db):
    owner = factory.account()

    response = client.post(
        "/companies/",
        headers=owner.headers,
        json={
            "tenant_id": str(owner.tenant.id),
            "legal_name": "Duplicada LTDA",
            "cnpj": owner.company.cnpj,
        },
    )

    assert response.status_code == 409
    assert events(db, "company.created", tenant_id=owner.tenant.id) == []


def test_member_change_is_audited_with_before_and_after(client, factory, db):
    owner = factory.account()
    accountant = factory.member(owner.tenant)

    client.patch(
        f"/tenants/{owner.tenant.id}/members/{accountant.membership.id}",
        headers=owner.headers,
        json={"all_companies": False, "company_ids": [str(owner.company.id)]},
    )

    [event] = events(db, "member.updated", entity_id=accountant.membership.id)
    assert event.details["user_id"] == str(accountant.user.id)
    assert event.details["changes"] == {
        "all_companies": {"from": True, "to": False},
        "company_ids": {"from": [], "to": [str(owner.company.id)]},
    }


# ---------- documentos e conciliacoes ----------

def test_document_upload_download_and_processing_are_audited(client, factory, db):
    account = factory.account()
    document_id = uuid.UUID(
        upload_and_process(client, account, [("2026-11-01", "Pix", "10.00")])
    )
    client.get(f"/documents/{document_id}/download", headers=account.company_headers())

    actions = [e.action for e in events(db, entity_id=document_id)]
    assert actions == ["document.uploaded", "document.processed", "document.downloaded"]

    [processed] = events(db, "document.processed", entity_id=document_id)
    assert processed.details["transactions_imported"] == 1
    assert processed.details["parser"] == "csv_v2"
    assert processed.company_id == account.company.id


def test_rejected_upload_is_not_audited(client, factory, db):
    account = factory.account()

    upload(client, account, b"nao e pdf", filename="x.pdf")

    assert events(db, "document.uploaded", company_id=account.company.id) == []


def test_reconciliation_and_reviews_are_audited(client, factory, db, suggested_run):
    account = factory.account()
    reconciliation_id, (first, second) = suggested_run(account)
    base = f"/reconciliations/{reconciliation_id}/matches"

    client.post(
        f"{base}/{first}/approve",
        headers=account.company_headers(),
        json={"note": "  Conferido com o comprovante.  "},
    )
    client.post(f"{base}/{second}/reject", headers=account.company_headers())

    [executed] = events(db, "reconciliation.executed")
    assert executed.entity_id == uuid.UUID(reconciliation_id)
    assert executed.details["suggested"] == 2

    [approved] = events(db, "match.approved", entity_id=uuid.UUID(first))
    assert approved.actor_user_id == account.user.id
    assert approved.details["note"] == "Conferido com o comprovante."
    assert len(events(db, "match.rejected", entity_id=uuid.UUID(second))) == 1

    # A decisao tambem fica no proprio match e aparece na listagem.
    matches = {
        m["id"]: m
        for m in client.get(base, headers=account.company_headers()).json()
    }
    assert matches[first]["reviewed_by"] == str(account.user.id)
    assert matches[first]["review_note"] == "Conferido com o comprovante."
    assert matches[first]["reviewed_at"] is not None
    assert matches[second]["review_note"] is None


def test_review_note_is_limited(client, factory, suggested_run):
    account = factory.account()
    reconciliation_id, (first, _) = suggested_run(account)

    response = client.post(
        f"/reconciliations/{reconciliation_id}/matches/{first}/approve",
        headers=account.company_headers(),
        json={"note": "x" * 1001},
    )

    assert response.status_code == 422


# ---------- consulta ----------

def test_owner_reads_only_own_tenant_history(client, factory):
    mine = factory.account()
    other = factory.account()
    for account in (mine, other):
        upload(client, account, csv_bytes([("2026-11-01", f"x {uuid.uuid4()}", "1.00")]))

    response = client.get(
        f"/tenants/{mine.tenant.id}/audit-logs", headers=mine.headers
    )

    assert response.status_code == 200
    body = response.json()
    assert [e["action"] for e in body] == ["document.uploaded"]
    assert {e["tenant_id"] for e in body} == {str(mine.tenant.id)}


def test_audit_log_filters(client, factory):
    owner = factory.account()
    second = factory.company(owner.tenant)
    upload_and_process(client, owner, [("2026-11-01", "Pix", "10.00")])
    upload(client, owner, csv_bytes([("2026-11-01", "Outro", "5.00")]), company=second)
    url = f"/tenants/{owner.tenant.id}/audit-logs"

    by_action = client.get(url, headers=owner.headers, params={"action": "document.processed"}).json()
    by_company = client.get(url, headers=owner.headers, params={"company_id": str(second.id)}).json()
    paginated = client.get(url, headers=owner.headers, params={"limit": 1}).json()

    assert [e["action"] for e in by_action] == ["document.processed"]
    assert [e["company_id"] for e in by_company] == [str(second.id)]
    assert len(paginated) == 1
    assert client.get(
        url, headers=owner.headers,
        params={"date_from": "2026-12-02", "date_to": "2026-12-01"},
    ).status_code == 422


def test_accountant_and_outsider_cannot_read_audit_logs(client, factory):
    owner = factory.account()
    accountant = factory.member(owner.tenant)
    outsider = factory.account()
    url = f"/tenants/{owner.tenant.id}/audit-logs"

    assert client.get(url, headers=accountant.headers).status_code == 403
    assert client.get(url, headers=outsider.headers).status_code == 404


# ---------- imutabilidade ----------

@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_logs SET action = 'adulterado'",
        "DELETE FROM audit_logs",
    ],
)
def test_app_user_cannot_change_audit_log(client, factory, db, statement):
    account = factory.account()
    upload(client, account, csv_bytes([("2026-11-01", "Pix", "10.00")]))

    with pytest.raises(DBAPIError) as error:
        with db.begin_nested():
            db.execute(text(statement))

    assert "permission denied" in str(error.value)
    assert len(events(db, "document.uploaded", company_id=account.company.id)) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_logs SET action = 'adulterado'",
        "DELETE FROM audit_logs",
    ],
)
def test_even_table_owner_cannot_change_audit_log(owner_engine, statement):
    """O gatilho vale tambem para o dono das tabelas (migrations, DBA)."""

    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(
                "INSERT INTO audit_logs (id, action) "
                "VALUES (gen_random_uuid(), 'teste.imutavel')"
            ))
            with pytest.raises(DBAPIError) as error:
                connection.execute(text(statement))
        finally:
            transaction.rollback()

    assert "somente inclusao" in str(error.value)


def test_match_without_review_has_no_reviewer(client, factory, db, suggested_run):
    account = factory.account()
    _, (first, _) = suggested_run(account)

    match = db.get(ReconciliationMatch, uuid.UUID(first))

    assert match.reviewed_by is None and match.reviewed_at is None
