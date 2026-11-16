
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.security import get_current_user
from app.models import (
    User,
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
)
from app.routes.transactions import get_company_for_read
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
    company_id=Depends(get_company_for_read),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return execute_reconciliation(
        db=db,
        company_id=company_id,
        user_id=current_user.id,
        bank_document_id=data.bank_document_id,
        accounting_document_id=data.accounting_document_id,
    )


@router.get(
    "/{reconciliation_id}/matches",
    response_model=list[ReconciliationMatchReviewOut],
)
def list_reconciliation_matches(
    reconciliation_id: UUID,
    company_id=Depends(get_company_for_read),
    db: Session = Depends(get_db),
):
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
            **grouped[match.id],
        }
        for match in matches
    ]


def update_suggestion_status(
    reconciliation_id: UUID,
    match_id: UUID,
    company_id: UUID,
    new_status: MatchStatus,
    db: Session,
):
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
    company_id=Depends(get_company_for_read),
    db: Session = Depends(get_db),
):
    return update_suggestion_status(
        reconciliation_id=reconciliation_id,
        match_id=match_id,
        company_id=company_id,
        new_status=MatchStatus.approved,
        db=db,
    )


@router.post(
    "/{reconciliation_id}/matches/{match_id}/reject",
    response_model=ReconciliationMatchOut,
)
def reject_suggestion(
    reconciliation_id: UUID,
    match_id: UUID,
    company_id=Depends(get_company_for_read),
    db: Session = Depends(get_db),
):
    return update_suggestion_status(
        reconciliation_id=reconciliation_id,
        match_id=match_id,
        company_id=company_id,
        new_status=MatchStatus.rejected,
        db=db,
    )
