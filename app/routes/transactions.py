import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Document,
    DocumentSource,
    Reconciliation,
    ReconciliationMatch,
    ReconciliationMatchItem,
    ReconciliationStatus,
    Transaction,
)
from app.permissions import CompanyAccess, company_viewer
from app.schemas import TransactionOut
from app.services.reconciliation_engine import LOCKED_STATUSES


router = APIRouter(prefix="/transactions", tags=["Transactions"])


def _locked(company_id):
    return (
        select(ReconciliationMatchItem.transaction_id)
        .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatchItem.reconciliation_id)
        .where(
            Reconciliation.company_id == company_id,
            Reconciliation.status == ReconciliationStatus.completed,
            ReconciliationMatch.status.in_(LOCKED_STATUSES),
        )
    )


def _filtered(access, document_id, date_from, date_to, source, bank_account_id, direction, q, reconciled):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=422,
            detail="A data inicial não pode ser posterior à data final.",
        )

    query = (
        select(Transaction)
        .join(Document, Transaction.document_id == Document.id)
        .where(Document.company_id == access.company_id)
    )
    if document_id:
        query = query.where(Transaction.document_id == document_id)
    if date_from:
        query = query.where(Transaction.transaction_date >= date_from)
    if date_to:
        query = query.where(Transaction.transaction_date <= date_to)
    if source:
        query = query.where(Document.source == DocumentSource(source))
    if bank_account_id:
        query = query.where(Document.bank_account_id == bank_account_id)
    if direction == "in":
        query = query.where(Transaction.amount > 0)
    elif direction == "out":
        query = query.where(Transaction.amount < 0)
    if q:
        term = f"%{q.strip()}%"
        query = query.where(
            Transaction.description.ilike(term) | Transaction.counterparty_name.ilike(term)
            | Transaction.counterparty_document.ilike(term)
        )
    if reconciled is True:
        query = query.where(Transaction.id.in_(_locked(access.company_id)))
    elif reconciled is False:
        query = query.where(Transaction.id.not_in(_locked(access.company_id)))
    return query


@router.get("/", response_model=list[TransactionOut])
def list_transactions(
    access: CompanyAccess = Depends(company_viewer),
    document_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    source: str | None = Query(default=None, pattern="^(bank|accounting)$"),
    bank_account_id: uuid.UUID | None = None,
    direction: str | None = Query(default=None, pattern="^(in|out)$"),
    q: str | None = Query(default=None, max_length=100),
    reconciled: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = _filtered(access, document_id, date_from, date_to, source, bank_account_id, direction, q, reconciled)
    transactions = db.scalars(
        query.order_by(Transaction.transaction_date.desc(), Transaction.row_number.asc())
        .offset(offset).limit(limit)
    ).all()

    locked = set()
    ids = [t.id for t in transactions]
    if ids:
        locked = set(db.scalars(_locked(access.company_id).where(ReconciliationMatchItem.transaction_id.in_(ids))))

    sources = {}
    doc_ids = {t.document_id for t in transactions}
    if doc_ids:
        sources = dict(db.execute(select(Document.id, Document.source).where(Document.id.in_(doc_ids))).all())

    return [
        {**TransactionOut.model_validate(t).model_dump(), "reconciled": t.id in locked,
         "source": getattr(sources.get(t.document_id), "value", sources.get(t.document_id))}
        for t in transactions
    ]


@router.get("/summary")
def transactions_summary(
    access: CompanyAccess = Depends(company_viewer),
    date_from: date | None = None,
    date_to: date | None = None,
    source: str | None = Query(default="bank", pattern="^(bank|accounting)$"),
    bank_account_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
):
    """Totais de entradas, saidas e pendentes de conciliacao no filtro."""
    base = _filtered(access, None, date_from, date_to, source, bank_account_id, None, None, None).subquery()
    inflow, outflow, count = db.execute(
        select(
            func.coalesce(func.sum(base.c.amount).filter(base.c.amount > 0), 0),
            func.coalesce(func.sum(base.c.amount).filter(base.c.amount < 0), 0),
            func.count(),
        )
    ).one()
    pending = db.scalar(
        select(func.count()).select_from(
            _filtered(access, None, date_from, date_to, source, bank_account_id, None, None, False).subquery()
        )
    )
    return {
        "inflow": str(Decimal(inflow).quantize(Decimal("0.01"))),
        "outflow": str(abs(Decimal(outflow)).quantize(Decimal("0.01"))),
        "transactions": count,
        "pending": pending,
    }
