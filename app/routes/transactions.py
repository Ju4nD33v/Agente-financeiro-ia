
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Transaction, Document
from app.permissions import CompanyAccess, company_member
from app.schemas import TransactionOut


router = APIRouter(prefix="/transactions", tags=["Transactions"])


@router.get("/", response_model=list[TransactionOut])
def list_transactions(
    access: CompanyAccess = Depends(company_member),
    document_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):

    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=422,
            detail="A data inicial não pode ser posterior à data final.",
        )

    query = (
        db.query(Transaction)
        .join(Document, Transaction.document_id == Document.id)
        .filter(Document.company_id == access.company_id)
    )

    if document_id:
        query = query.filter(Transaction.document_id == document_id)

    if date_from:
        query = query.filter(
            Transaction.transaction_date >= date_from
        )

    if date_to:
        query = query.filter(
            Transaction.transaction_date <= date_to
        )

    transactions = (
        query
        .order_by(
            Transaction.transaction_date.desc(),
            Transaction.row_number.asc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    return transactions
