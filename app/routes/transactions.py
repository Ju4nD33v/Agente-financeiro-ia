
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.security import get_current_user
from app.models import Transaction, Document, Company, Membership, Tenant, User
from app.schemas import TransactionOut


router = APIRouter(prefix="/transactions", tags=["Transactions"])


def get_company_for_read(
    x_company_id: uuid.UUID = Header(..., alias="X-Company-Id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> uuid.UUID:

    membership = (
        db.query(Membership)
        .join(Company, Company.tenant_id == Membership.tenant_id)
        .join(Tenant, Tenant.id == Company.tenant_id)
        .filter(
            Company.id == x_company_id,
            Membership.user_id == current_user.id,
            Company.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
        .first()
    )

    if membership is None:
        raise HTTPException(
            status_code=404,
            detail="Empresa não encontrada ou sem acesso.",
        )

    return x_company_id


@router.get("/", response_model=list[TransactionOut])
def list_transactions(
    company_id: uuid.UUID = Depends(get_company_for_read),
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
        .filter(Document.company_id == company_id)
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
