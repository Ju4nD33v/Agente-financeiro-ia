"""Automacoes agendadas (worker)."""

import contextlib
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import worker
from app.models import FiscalFinding, Integration, JobRun, RefreshToken, TaxRecord
from app.services import mailer
from app.services.billing import start_trial
from app.services.financial import service as financial
from app.tenant_context import set_tenant


@pytest.fixture
def run(db, monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "SESSION_FACTORY", lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(financial, "today", lambda: date(2026, 12, 20))

    def execute(job):
        result = worker.run_job(job)
        assert result is not None
        return result
    return execute


def test_sync_integrations_job_uses_sandbox(client, factory, run, db):
    account = factory.account()
    created = client.post("/integrations", headers=account.company_headers(), json={
        "provider": "receita_federal_cbs", "name": "Receita", "config": {"sandbox": True}})
    assert created.status_code == 201

    result = run("sync_integrations")
    assert result.status == "succeeded", result.details
    assert result.details["succeeded"] >= 1
    integration = db.get(Integration, created.json()["id"])
    assert integration.last_sync_status == "succeeded"
    assert db.scalars(select(TaxRecord).where(TaxRecord.company_id == account.company.id)).first() is not None


def test_refresh_fiscal_findings_job(factory, run, db):
    account = factory.account()
    set_tenant(db, account.tenant.id)
    db.add(TaxRecord(tenant_id=account.tenant.id, company_id=account.company.id, tax="cbs", record_type="debit",
                     period=date(2026, 11, 1), external_id="D1", amount=100, due_date=date(2026, 12, 10),
                     status="open"))
    db.flush()
    result = run("refresh_fiscal_findings")
    assert result.status == "succeeded" and result.details["companies"] >= 1
    finding = db.scalar(select(FiscalFinding).where(FiscalFinding.company_id == account.company.id))
    assert finding.finding_type == "cbs_debit_overdue"


def test_overdue_alerts_job(client, factory, run, monkeypatch):
    outbox = []
    monkeypatch.setattr(mailer, "outbox", outbox)
    account = factory.account()
    response = client.post("/financial/entries", headers=account.company_headers(), json={
        "kind": "payable", "description": "Aluguel", "amount": "100.00", "due_date": "2026-12-01"})
    assert response.status_code == 201

    result = run("overdue_alerts")
    assert result.status == "succeeded"
    mine = [m for m in outbox if m["To"] == account.user.email]
    assert len(mine) == 1 and "vencida" in mine[0].get_content()


def test_subscription_lifecycle_job(factory, run, db):
    account = factory.account()
    subscription = start_trial(db, account.tenant.id)
    subscription.cancel_at_period_end = True
    subscription.current_period_end = datetime.now(timezone.utc) - timedelta(days=1)
    db.flush()
    assert run("subscription_lifecycle").details["cancelled"] >= 1
    db.refresh(subscription)
    assert subscription.status == "cancelled"


def test_cleanup_and_scheduling(factory, run, db):
    account = factory.account()
    db.add(RefreshToken(user_id=account.user.id, token_hash="x" * 64,
                        expires_at=datetime.now(timezone.utc) - timedelta(days=40)))
    db.flush()
    assert run("cleanup_tokens").details["refresh_tokens"] >= 1

    assert worker.is_due(db, "cleanup_tokens", 3600) is False
    assert worker.is_due(db, "overdue_alerts", 3600) is True
    assert db.scalars(select(JobRun).where(JobRun.job == "cleanup_tokens")).first().finished_at is not None


def test_failed_job_is_recorded(run, monkeypatch):
    def broken(db):
        raise RuntimeError("falhou")
    monkeypatch.setitem(worker.JOBS, "cleanup_tokens", (broken, 60))
    result = run("cleanup_tokens")
    assert result.status == "failed" and result.details == {"error": "RuntimeError"}
