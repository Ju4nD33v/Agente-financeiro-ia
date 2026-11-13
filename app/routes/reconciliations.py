
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.security import get_current_user
from app.models import User
from app.schemas import (
    ReconciliationCreateIn,
    ReconciliationOut,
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
