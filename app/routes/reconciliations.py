
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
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
