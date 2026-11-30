import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import changes, record_event
from app.database import get_db
from app.models import BankAccount
from app.permissions import CompanyAccess, company_member
from app.schemas import BankAccountCreateIn, BankAccountOut, BankAccountUpdateIn


router = APIRouter(
    prefix="/bank-accounts",
    tags=["Contas bancarias"],
)


def get_bank_account(
    db: Session,
    access: CompanyAccess,
    bank_account_id: uuid.UUID,
    lock: bool = False,
) -> BankAccount:
    query = select(BankAccount).where(
        BankAccount.id == bank_account_id,
        BankAccount.company_id == access.company_id,
    )

    if lock:
        query = query.with_for_update()

    account = db.scalar(query)

    if account is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conta bancária não encontrada.",
        )

    return account


def _audit(db, access, action, account, details=None):
    record_event(
        db,
        action=action,
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type="bank_account",
        entity_id=account.id,
        details=details,
    )


@router.post(
    "/",
    response_model=BankAccountOut,
    status_code=status.HTTP_201_CREATED,
)
def create_bank_account(
    data: BankAccountCreateIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    account = BankAccount(company_id=access.company_id, **data.model_dump())

    try:
        db.add(account)
        db.flush()
        _audit(db, access, "bank_account.created", account, {
            "bank_code": account.bank_code,
            "branch": account.branch,
            "account_number": account.account_number,
        })
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if "uq_bank_accounts_company_account" in str(error.orig):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Esta conta já está cadastrada para a empresa.",
            )
        raise

    db.refresh(account)
    return account


@router.get("/", response_model=list[BankAccountOut])
def list_bank_accounts(
    include_inactive: bool = False,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    query = select(BankAccount).where(BankAccount.company_id == access.company_id)

    if not include_inactive:
        query = query.where(BankAccount.is_active.is_(True))

    return db.scalars(
        query.order_by(BankAccount.bank_code, BankAccount.branch, BankAccount.account_number)
    ).all()


@router.get("/{bank_account_id}", response_model=BankAccountOut)
def read_bank_account(
    bank_account_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return get_bank_account(db, access, bank_account_id)


@router.patch("/{bank_account_id}", response_model=BankAccountOut)
def update_bank_account(
    bank_account_id: uuid.UUID,
    data: BankAccountUpdateIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    account = get_bank_account(db, access, bank_account_id, lock=True)

    update = data.model_dump(exclude_unset=True)
    before = {field: getattr(account, field) for field in update}
    before = {k: (v.value if hasattr(v, "value") else v) for k, v in before.items()}

    for field, value in update.items():
        setattr(account, field, value)

    _audit(db, access, "bank_account.updated", account, {"changes": changes(before, update)})
    db.commit()
    db.refresh(account)
    return account


@router.patch("/{bank_account_id}/deactivate", response_model=BankAccountOut)
def deactivate_bank_account(
    bank_account_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    account = get_bank_account(db, access, bank_account_id, lock=True)

    if not account.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esta conta já está desativada.",
        )

    account.is_active = False
    _audit(db, access, "bank_account.deactivated", account)
    db.commit()
    db.refresh(account)
    return account
