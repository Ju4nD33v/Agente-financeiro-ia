
from datetime import date, datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db
from app.models import (
    Reconciliation,
    ReconciliationMatch,
    ReconciliationMatchItem,
    Transaction,
    MatchStatus,
    Document,
    DocumentSource,
)
from app.schemas import (
    ReconciliationCreateIn,
    ReconciliationOut,
    ReconciliationMatchOut,
    ReconciliationMatchReviewOut,
    ReviewDecisionIn,
    ReconciliationSummaryOut,
)
from app.permissions import CompanyAccess, company_member
from app.services.reconciliation_engine import execute_reconciliation


router = APIRouter(
    prefix="/reconciliations",
    tags=["Reconciliations"],
)


@router.post(
    "/",
    response_model=ReconciliationOut,
    status_code=201,
)
def create_reconciliation(
    data: ReconciliationCreateIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return execute_reconciliation(
        db=db,
        company_id=access.company_id,
        user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        bank_document_id=data.bank_document_id,
        accounting_document_id=data.accounting_document_id,
    )


def _summaries(db: Session, reconciliations) -> list[dict]:
    ids = [r.id for r in reconciliations]
    counts = {r_id: {} for r_id in ids}

    if ids:
        rows = db.execute(
            select(
                ReconciliationMatch.reconciliation_id,
                ReconciliationMatch.status,
                func.count(),
            )
            .where(ReconciliationMatch.reconciliation_id.in_(ids))
            .group_by(ReconciliationMatch.reconciliation_id, ReconciliationMatch.status)
        ).all()

        for reconciliation_id, status, total in rows:
            counts[reconciliation_id][status.value] = total

    return [
        {
            **{
                field: getattr(r, field)
                for field in (
                    "id", "company_id", "bank_account_id", "bank_document_id",
                    "accounting_document_id", "period_start", "period_end",
                    "created_by", "started_at", "finished_at", "created_at",
                )
            },
            "status": r.status.value,
            "match_counts": counts[r.id],
        }
        for r in reconciliations
    ]


@router.get(
    "/",
    response_model=list[ReconciliationSummaryOut],
)
def list_reconciliations(
    bank_account_id: UUID | None = None,
    status: str | None = Query(default=None, pattern="^(pending|processing|completed|failed)$"),
    period_from: date | None = None,
    period_to: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    if period_from and period_to and period_from > period_to:
        raise HTTPException(
            status_code=422,
            detail="A data inicial não pode ser posterior à data final.",
        )

    query = select(Reconciliation).where(Reconciliation.company_id == access.company_id)

    if bank_account_id:
        query = query.where(Reconciliation.bank_account_id == bank_account_id)

    if status:
        query = query.where(Reconciliation.status == status)

    # Periodos que se sobrepoem ao intervalo pedido.
    if period_from:
        query = query.where(Reconciliation.period_end >= period_from)

    if period_to:
        query = query.where(Reconciliation.period_start <= period_to)

    reconciliations = db.scalars(
        query
        # Mais recentes primeiro (inicio real da execucao).
        .order_by(
            Reconciliation.started_at.desc().nulls_last(),
            Reconciliation.created_at.desc(),
            Reconciliation.id,
        )
        .offset(offset)
        .limit(limit)
    ).all()

    return _summaries(db, reconciliations)


@router.get(
    "/{reconciliation_id}",
    response_model=ReconciliationSummaryOut,
)
def read_reconciliation(
    reconciliation_id: UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    reconciliation = db.scalar(
        select(Reconciliation).where(
            Reconciliation.id == reconciliation_id,
            Reconciliation.company_id == access.company_id,
        )
    )

    if reconciliation is None:
        raise HTTPException(status_code=404, detail="Conciliação não encontrada.")

    return _summaries(db, [reconciliation])[0]


@router.get(
    "/{reconciliation_id}/matches",
    response_model=list[ReconciliationMatchReviewOut],
)
def list_reconciliation_matches(
    reconciliation_id: UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    company_id = access.company_id

    reconciliation = (
        db.query(Reconciliation)
        .filter(
            Reconciliation.id == reconciliation_id,
            Reconciliation.company_id == company_id,
        )
        .first()
    )

    if reconciliation is None:
        raise HTTPException(
            status_code=404,
            detail="Conciliação não encontrada.",
        )

    matches = (
        db.query(ReconciliationMatch)
        .filter(
            ReconciliationMatch.reconciliation_id == reconciliation_id
        )
        .order_by(ReconciliationMatch.created_at.asc())
        .all()
    )

    if not matches:
        return []

    match_ids = [match.id for match in matches]

    items = (
        db.query(
            ReconciliationMatchItem.match_id,
            Transaction,
            Document.source,
        )
        .join(
            Transaction,
            Transaction.id == ReconciliationMatchItem.transaction_id,
        )
        .join(
            Document,
            Document.id == Transaction.document_id,
        )
        .filter(
            ReconciliationMatchItem.reconciliation_id == reconciliation_id,
            ReconciliationMatchItem.match_id.in_(match_ids),
            Document.company_id == company_id,
        )
        .order_by(
            Transaction.transaction_date.asc(),
            Transaction.row_number.asc(),
        )
        .all()
    )

    grouped = {
        match.id: {
            "bank_transactions": [],
            "accounting_transactions": [],
        }
        for match in matches
    }

    for match_id, transaction, source in items:
        if source == DocumentSource.bank:
            grouped[match_id]["bank_transactions"].append(transaction)

        elif source == DocumentSource.accounting:
            grouped[match_id]["accounting_transactions"].append(transaction)

    return [
        {
            "id": match.id,
            "status": match.status.value,
            "confidence": match.confidence,
            "rule": match.rule,
            "explanation": match.explanation,
            "reviewed_by": match.reviewed_by,
            "reviewed_at": match.reviewed_at,
            "review_note": match.review_note,
            **grouped[match.id],
        }
        for match in matches
    ]


def update_suggestion_status(
    reconciliation_id: UUID,
    match_id: UUID,
    access: CompanyAccess,
    new_status: MatchStatus,
    db: Session,
    note: str | None = None,
):
    company_id = access.company_id

    reconciliation = (
        db.query(Reconciliation)
        .filter(
            Reconciliation.id == reconciliation_id,
            Reconciliation.company_id == company_id,
        )
        .first()
    )

    if reconciliation is None:
        raise HTTPException(
            status_code=404,
            detail="Conciliação não encontrada.",
        )

    match = (
        db.query(ReconciliationMatch)
        .filter(
            ReconciliationMatch.id == match_id,
            ReconciliationMatch.reconciliation_id == reconciliation_id,
        )
        .with_for_update()
        .first()
    )

    if match is None:
        raise HTTPException(
            status_code=404,
            detail="Conciliação não encontrada.",
        )

    if match.status != MatchStatus.suggested:
        raise HTTPException(
            status_code=409,
            detail="Esta sugestão já foi revisada ou não está pendente.",
        )

    match.status = new_status
    match.reviewed_by = access.user.id
    match.reviewed_at = datetime.now(timezone.utc)
    match.review_note = note

    record_event(
        db,
        action=f"match.{new_status.value}",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=company_id,
        entity_type="reconciliation_match",
        entity_id=match.id,
        details={
            "reconciliation_id": reconciliation_id,
            "previous_status": MatchStatus.suggested.value,
            "note": note,
        },
    )

    db.commit()
    db.refresh(match)

    return match


@router.post(
    "/{reconciliation_id}/matches/{match_id}/approve",
    response_model=ReconciliationMatchOut,
)
def approve_suggestion(
    reconciliation_id: UUID,
    match_id: UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return update_suggestion_status(
        reconciliation_id=reconciliation_id,
        match_id=match_id,
        access=access,
        new_status=MatchStatus.approved,
        db=db,
        note=data.note if data else None,
    )


@router.post(
    "/{reconciliation_id}/matches/{match_id}/reject",
    response_model=ReconciliationMatchOut,
)
def reject_suggestion(
    reconciliation_id: UUID,
    match_id: UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return update_suggestion_status(
        reconciliation_id=reconciliation_id,
        match_id=match_id,
        access=access,
        new_status=MatchStatus.rejected,
        db=db,
        note=data.note if data else None,
    )
