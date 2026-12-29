"""
Automacoes agendadas (Modulo 10).

    python -m app.worker            # laco continuo (processo separado da API)
    python -m app.worker --once     # executa o que estiver vencido e sai (cron)
    python -m app.worker --job sync_integrations   # forca um job

Cada execucao fica em job_runs. Um advisory lock do PostgreSQL impede
que dois workers rodem o mesmo job ao mesmo tempo. O worker usa o mesmo
usuario restrito da API: para ler dados de cada organizacao ele define
`app.tenant_id` (RLS) organizacao por organizacao.
"""

import argparse
import hashlib
import logging
import signal
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    Company,
    FiscalDocument,
    Integration,
    JobRun,
    Membership,
    PasswordResetToken,
    RefreshToken,
    Subscription,
    TaxRecord,
    Tenant,
    User,
)
from app.observability import configure_logging
from app.services import billing, mailer
from app.services.financial import service as financial
from app.services.fiscal import reconciliation as fiscal_reconciliation
from app.services.integrations import registry
from app.services.integrations.base import IntegrationError
from app.storage import LocalStorage
from app.tenant_context import set_tenant


logger = logging.getLogger("app.worker")

TICK_SECONDS = 60
# Fabrica de sessoes (substituida nos testes).
SESSION_FACTORY = SessionLocal


def _active_tenants(db: Session) -> list:
    return list(db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))))


@contextmanager
def _session_for(tenant_id):
    """Sessao com a organizacao definida (RLS)."""
    with SESSION_FACTORY() as db:
        set_tenant(db, tenant_id)
        yield db


# ------------------------------------------------------------------ jobs

def sync_integrations(db: Session) -> dict:
    """Sincroniza integracoes ativas (Receita, Open Finance, NF-e, ERP)."""
    settings = get_settings()
    storage = LocalStorage(base_dir=settings.storage_dir)
    result = {"succeeded": 0, "failed": 0}
    for tenant_id in _active_tenants(db):
        with _session_for(tenant_id) as tdb:
            rows = tdb.execute(
                select(Integration.id, Company.id)
                .join(Company, Company.id == Integration.company_id)
                .where(Integration.status != "inactive", Company.is_active.is_(True))
            ).all()
        for integration_id, company_id in rows:
            with _session_for(tenant_id) as tdb:
                integration = tdb.scalar(
                    select(Integration).where(Integration.id == integration_id).with_for_update(skip_locked=True)
                )
                if integration is None:
                    continue
                if not billing.feature_available(tdb, tenant_id, billing.INTEGRATION_FEATURES.get(integration.provider)):
                    continue
                company = tdb.get(Company, company_id)
                try:
                    registry.run_sync(tdb, integration, company, storage=storage)
                    result["succeeded"] += 1
                except IntegrationError as error:
                    result["failed"] += 1
                    logger.warning("Integracao %s falhou: %s", integration_id, error)
                except Exception:
                    tdb.rollback()
                    result["failed"] += 1
                    logger.exception("Erro inesperado na integracao %s", integration_id)
                    continue
                tdb.commit()
    return result


def refresh_fiscal_findings(db: Session) -> dict:
    """Reexecuta a conciliacao fiscal do mes atual e do anterior."""
    today = financial.today()
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    runs = 0
    for tenant_id in _active_tenants(db):
        with _session_for(tenant_id) as tdb:
            if not billing.feature_available(tdb, tenant_id, "conciliacao_fiscal"):
                continue
            companies = tdb.scalars(select(Company).where(Company.is_active.is_(True))).all()
            for company in companies:
                has_data = tdb.scalar(
                    select(func.count(FiscalDocument.id)).where(FiscalDocument.company_id == company.id)
                ) or tdb.scalar(select(func.count(TaxRecord.id)).where(TaxRecord.company_id == company.id))
                if not has_data:
                    continue
                fiscal_reconciliation.run(tdb, company, start, today)
                runs += 1
            tdb.commit()
    return {"companies": runs, "period_start": start.isoformat(), "period_end": today.isoformat()}


def overdue_alerts(db: Session) -> dict:
    """Resumo diario por e-mail para owners/admins: contas vencidas e a vencer."""
    sent = 0
    reference = financial.today()
    for tenant_id in _active_tenants(db):
        with _session_for(tenant_id) as tdb:
            lines = []
            for company in tdb.scalars(select(Company).where(Company.is_active.is_(True))):
                summary = financial.summary(tdb, company.id)
                if summary["alerts"]:
                    lines.append(f"{company.legal_name}:")
                    lines += [f"  - {alert}" for alert in summary["alerts"]]
            if not lines:
                continue
            recipients = tdb.scalars(
                select(User.email).join(Membership, Membership.user_id == User.id).where(
                    Membership.tenant_id == tenant_id, Membership.role.in_(("owner", "admin")),
                    User.is_active.is_(True),
                )
            ).all()
            body = (f"Alertas financeiros de {reference:%d/%m/%Y}\n\n" + "\n".join(lines)
                    + "\n\nAcesse o sistema para ver os detalhes.")
            for email in recipients:
                if mailer.send_email(email, "Contas vencidas e a vencer", body):
                    sent += 1
    return {"emails": sent}


def subscription_lifecycle(db: Session) -> dict:
    """Encerra assinaturas canceladas ao fim do periodo."""
    now = datetime.now(timezone.utc)
    ended = db.scalars(
        select(Subscription).where(
            Subscription.cancel_at_period_end.is_(True), Subscription.status != "cancelled",
            Subscription.current_period_end < now,
        ).with_for_update(skip_locked=True)
    ).all()
    for subscription in ended:
        subscription.status = "cancelled"
    db.commit()
    return {"cancelled": len(ended)}


def cleanup_tokens(db: Session) -> dict:
    """Remove sessoes e links de redefinicao expirados ha mais de 30 dias."""
    limit = datetime.now(timezone.utc) - timedelta(days=30)
    sessions = db.execute(delete(RefreshToken).where(RefreshToken.expires_at < limit)).rowcount
    resets = db.execute(delete(PasswordResetToken).where(PasswordResetToken.expires_at < limit)).rowcount
    db.commit()
    return {"refresh_tokens": sessions, "password_reset_tokens": resets}


# nome -> (funcao, intervalo em segundos)
JOBS = {
    "sync_integrations": (sync_integrations, 6 * 3600),
    "refresh_fiscal_findings": (refresh_fiscal_findings, 24 * 3600),
    "overdue_alerts": (overdue_alerts, 24 * 3600),
    "subscription_lifecycle": (subscription_lifecycle, 3600),
    "cleanup_tokens": (cleanup_tokens, 24 * 3600),
}


# ------------------------------------------------------------------ execucao

def _lock_key(job: str) -> int:
    return int(hashlib.sha256(f"worker:{job}".encode()).hexdigest()[:15], 16)


def is_due(db: Session, job: str, interval: int) -> bool:
    last = db.scalar(select(func.max(JobRun.started_at)).where(JobRun.job == job))
    return last is None or last <= datetime.now(timezone.utc) - timedelta(seconds=interval)


def run_job(job: str, session_factory=None) -> JobRun | None:
    session_factory = session_factory or SESSION_FACTORY
    function, _ = JOBS[job]
    with session_factory() as lock_db:
        locked = lock_db.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _lock_key(job)})
        if not locked:
            logger.info("Job %s ja esta em execucao em outro worker.", job)
            return None
        try:
            with session_factory() as db:
                run = JobRun(job=job, status="running", started_at=datetime.now(timezone.utc))
                db.add(run)
                db.commit()
                try:
                    details = function(db)
                    run.status = "succeeded"
                    run.details = details
                except Exception as error:  # registra e segue para os proximos jobs
                    db.rollback()
                    logger.exception("Job %s falhou.", job)
                    run = db.merge(run)
                    run.status = "failed"
                    run.details = {"error": type(error).__name__}
                run.finished_at = datetime.now(timezone.utc)
                db.commit()
                db.refresh(run)
                logger.info("Job %s: %s %s", job, run.status, run.details)
                return run
        finally:
            lock_db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _lock_key(job)})
            lock_db.commit()


def run_due_jobs(session_factory=None) -> list[str]:
    session_factory = session_factory or SESSION_FACTORY
    executed = []
    for job, (_, interval) in JOBS.items():
        with session_factory() as db:
            due = is_due(db, job, interval)
        if due and run_job(job, session_factory) is not None:
            executed.append(job)
    return executed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Automações agendadas")
    parser.add_argument("--once", action="store_true", help="executa os jobs vencidos e sai")
    parser.add_argument("--job", choices=sorted(JOBS), help="executa este job agora e sai")
    args = parser.parse_args(argv)

    configure_logging(get_settings())

    if args.job:
        run = run_job(args.job)
        return 0 if run is None or run.status == "succeeded" else 1
    if args.once:
        run_due_jobs()
        return 0

    stopping = {"value": False}

    def stop(*_):
        stopping["value"] = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("Worker iniciado: %s", ", ".join(JOBS))
    while not stopping["value"]:
        try:
            run_due_jobs()
        except Exception:
            logger.exception("Falha no ciclo do worker.")
        for _ in range(TICK_SECONDS):
            if stopping["value"]:
                break
            time.sleep(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
