"""Contas a pagar e a receber, fornecedores/clientes e baixas (Modulo 5)."""

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import changes, record_event
from app.database import get_db
from app.models import (
    Counterparty,
    Document,
    DocumentSource,
    DocumentStatus,
    FinancialEntry,
    FinancialSettlement,
    FiscalDocument,
    Transaction,
)
from app.permissions import CompanyAccess, company_member, company_viewer
from app.services.billing import require_subscription
from app.schemas import (
    CounterpartyIn,
    CounterpartyOut,
    CounterpartyUpdateIn,
    EntryFromDocumentIn,
    FinancialEntryIn,
    FinancialEntryOut,
    FinancialEntryUpdateIn,
    ManualSettlementIn,
    ReviewDecisionIn,
    SettlementOut,
    SettlementSuggestIn,
)
from app.services.financial import service


router = APIRouter(prefix="/financial", tags=["Financeiro"])


def _audit(db, access, action, entity_type, entity_id, details=None):
    record_event(
        db,
        action=action,
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def _counterparty(db, access, counterparty_id, lock=False) -> Counterparty:
    query = select(Counterparty).where(
        Counterparty.id == counterparty_id, Counterparty.company_id == access.company_id
    )
    if lock:
        query = query.with_for_update()
    counterparty = db.scalar(query)
    if counterparty is None:
        raise HTTPException(status_code=404, detail="Fornecedor/cliente não encontrado.")
    return counterparty


def _entry(db, access, entry_id, lock=False) -> FinancialEntry:
    query = select(FinancialEntry).where(
        FinancialEntry.id == entry_id, FinancialEntry.company_id == access.company_id
    )
    if lock:
        query = query.with_for_update()
    entry = db.scalar(query)
    if entry is None:
        raise HTTPException(status_code=404, detail="Conta não encontrada.")
    return entry


def _entries_out(db, entries) -> list[dict]:
    ids = {e.counterparty_id for e in entries if e.counterparty_id}
    counterparties = {
        c.id: c for c in db.scalars(select(Counterparty).where(Counterparty.id.in_(ids))).all()
    } if ids else {}
    return [service.entry_out(e, counterparties.get(e.counterparty_id)) for e in entries]


# ------------------------------------------------------------ fornecedores/clientes

@router.post("/counterparties", response_model=CounterpartyOut, status_code=201)
def create_counterparty(
    data: CounterpartyIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    counterparty = Counterparty(company_id=access.company_id, **data.model_dump())
    try:
        db.add(counterparty)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Já existe cadastro com este CPF/CNPJ.")
    _audit(db, access, "counterparty.created", "counterparty", counterparty.id,
           {"name": counterparty.name, "kind": counterparty.kind})
    db.commit()
    db.refresh(counterparty)
    return counterparty


@router.get("/counterparties", response_model=list[CounterpartyOut])
def list_counterparties(
    kind: str | None = Query(default=None, pattern="^(supplier|customer|both)$"),
    search: str | None = Query(default=None, max_length=100),
    include_inactive: bool = False,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    query = select(Counterparty).where(Counterparty.company_id == access.company_id)
    if kind:
        query = query.where(or_(Counterparty.kind == kind, Counterparty.kind == "both"))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(or_(Counterparty.name.ilike(pattern), Counterparty.document.ilike(pattern)))
    if not include_inactive:
        query = query.where(Counterparty.is_active.is_(True))
    return db.scalars(query.order_by(Counterparty.name).limit(500)).all()


@router.patch("/counterparties/{counterparty_id}", response_model=CounterpartyOut)
def update_counterparty(
    counterparty_id: uuid.UUID,
    data: CounterpartyUpdateIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    counterparty = _counterparty(db, access, counterparty_id, lock=True)
    update = data.model_dump(exclude_unset=True)
    before = {k: getattr(counterparty, k) for k in update}
    for key, value in update.items():
        setattr(counterparty, key, value)
    _audit(db, access, "counterparty.updated", "counterparty", counterparty.id,
           {"changes": changes(before, update)})
    db.commit()
    db.refresh(counterparty)
    return counterparty


# ------------------------------------------------------------ contas

@router.post("/entries", response_model=list[FinancialEntryOut], status_code=201)
def create_entries(
    data: FinancialEntryIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Cria uma conta (ou todas as ocorrencias de uma conta recorrente)."""

    if data.counterparty_id:
        _counterparty(db, access, data.counterparty_id)

    group = uuid.uuid4() if data.recurrence != "none" else None
    entries = []
    for step in range(data.occurrences):
        entry = FinancialEntry(
            company_id=access.company_id,
            kind=data.kind,
            counterparty_id=data.counterparty_id,
            description=data.description,
            category=data.category,
            amount=data.amount,
            issue_date=data.issue_date,
            due_date=service.add_period(data.due_date, data.recurrence, step),
            status="open",
            recurrence=data.recurrence,
            recurrence_group_id=group,
            installment_number=f"{step + 1}/{data.occurrences}" if data.occurrences > 1 else None,
            notes=data.notes,
            created_by=access.user.id,
        )
        db.add(entry)
        entries.append(entry)
    db.flush()

    _audit(db, access, "financial_entry.created", "financial_entry", entries[0].id, {
        "kind": data.kind, "amount": data.amount, "occurrences": data.occurrences,
        "recurrence": data.recurrence,
    })
    db.commit()
    return _entries_out(db, entries)


@router.get("/entries", response_model=list[FinancialEntryOut])
def list_entries(
    kind: str | None = Query(default=None, pattern="^(payable|receivable)$"),
    status: str | None = Query(default=None, pattern="^(open|partial|paid|cancelled|overdue|pending)$"),
    due_from: date | None = None,
    due_to: date | None = None,
    counterparty_id: uuid.UUID | None = None,
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """status: open, partial, paid, cancelled, overdue (vencidas) ou pending (open+partial)."""

    query = select(FinancialEntry).where(FinancialEntry.company_id == access.company_id)
    if kind:
        query = query.where(FinancialEntry.kind == kind)
    if status == "overdue":
        query = query.where(
            FinancialEntry.status.in_(("open", "partial")),
            FinancialEntry.due_date < service.today(),
        )
    elif status == "pending":
        query = query.where(FinancialEntry.status.in_(("open", "partial")))
    elif status:
        query = query.where(FinancialEntry.status == status)
    if due_from:
        query = query.where(FinancialEntry.due_date >= due_from)
    if due_to:
        query = query.where(FinancialEntry.due_date <= due_to)
    if counterparty_id:
        query = query.where(FinancialEntry.counterparty_id == counterparty_id)
    if search:
        query = query.where(FinancialEntry.description.ilike(f"%{search.strip()}%"))

    entries = db.scalars(
        query.order_by(FinancialEntry.due_date, FinancialEntry.created_at).offset(offset).limit(limit)
    ).all()
    return _entries_out(db, entries)


@router.get("/upcoming", response_model=list[FinancialEntryOut])
def upcoming_entries(
    days: int = Query(default=7, ge=1, le=90),
    kind: str | None = Query(default=None, pattern="^(payable|receivable)$"),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """Contas que vencem nos proximos `days` dias (inclui hoje)."""

    start = service.today()
    query = select(FinancialEntry).where(
        FinancialEntry.company_id == access.company_id,
        FinancialEntry.status.in_(("open", "partial")),
        FinancialEntry.due_date.between(start, start + timedelta(days=days)),
    )
    if kind:
        query = query.where(FinancialEntry.kind == kind)
    return _entries_out(db, db.scalars(query.order_by(FinancialEntry.due_date)).all())


@router.get("/summary")
def financial_summary(
    days: int = Query(default=7, ge=1, le=90),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """Totais em aberto, vencidos, a vencer, inadimplencia e alertas."""
    return service.summary(db, access.company_id, days)


@router.get("/recurring-expenses")
def recurring_expenses(
    months: int = Query(default=6, ge=3, le=24),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """Despesas recorrentes identificadas nos extratos (sugestao de cadastro)."""
    return service.recurring_expenses(db, access.company_id, months)


@router.get("/entries/{entry_id}", response_model=FinancialEntryOut)
def read_entry(
    entry_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    return _entries_out(db, [_entry(db, access, entry_id)])[0]


@router.patch("/entries/{entry_id}", response_model=FinancialEntryOut)
def update_entry(
    entry_id: uuid.UUID,
    data: FinancialEntryUpdateIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    entry = _entry(db, access, entry_id, lock=True)
    if entry.status in ("paid", "cancelled"):
        raise HTTPException(status_code=409, detail="Contas pagas ou canceladas não podem ser alteradas.")

    update = data.model_dump(exclude_unset=True)
    if update.get("counterparty_id"):
        _counterparty(db, access, update["counterparty_id"])
    if "amount" in update and update["amount"] < entry.paid_amount:
        raise HTTPException(status_code=422, detail="O valor não pode ser menor que o já pago.")

    before = {k: getattr(entry, k) for k in update}
    for key, value in update.items():
        setattr(entry, key, value)
    service.refresh_status(entry)

    _audit(db, access, "financial_entry.updated", "financial_entry", entry.id,
           {"changes": changes(before, update)})
    db.commit()
    db.refresh(entry)
    return _entries_out(db, [entry])[0]


@router.post("/entries/{entry_id}/cancel", response_model=FinancialEntryOut)
def cancel_entry(
    entry_id: uuid.UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    entry = _entry(db, access, entry_id, lock=True)
    if entry.status == "cancelled":
        raise HTTPException(status_code=409, detail="Conta já cancelada.")
    if entry.paid_amount and entry.paid_amount > 0:
        raise HTTPException(status_code=409, detail="Estorne as baixas antes de cancelar a conta.")
    entry.status = "cancelled"
    _audit(db, access, "financial_entry.cancelled", "financial_entry", entry.id,
           {"note": data.note if data else None})
    db.commit()
    db.refresh(entry)
    return _entries_out(db, [entry])[0]


@router.post("/entries/from-fiscal-document/{fiscal_document_id}",
             response_model=list[FinancialEntryOut], status_code=201)
def entries_from_fiscal_document(
    fiscal_document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """NF de entrada gera contas a pagar; de saida, a receber (por parcela)."""

    require_subscription(db, access.company.tenant_id, "conciliacao_fiscal")
    fiscal = db.scalar(
        select(FiscalDocument).where(
            FiscalDocument.id == fiscal_document_id,
            FiscalDocument.company_id == access.company_id,
        ).with_for_update()
    )
    if fiscal is None:
        raise HTTPException(status_code=404, detail="Documento fiscal não encontrado.")

    entries = service.entries_from_fiscal_document(db, fiscal, access.user.id)
    _audit(db, access, "financial_entry.created_from_fiscal_document", "fiscal_document", fiscal.id,
           {"entries": [str(e.id) for e in entries]})
    db.commit()
    return _entries_out(db, entries)


@router.post("/entries/from-document/{document_id}", response_model=FinancialEntryOut, status_code=201)
def entry_from_document(
    document_id: uuid.UUID,
    data: EntryFromDocumentIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Boleto ou comprovante processado (e conferido) vira uma conta."""

    document = db.scalar(
        select(Document).where(
            Document.id == document_id, Document.company_id == access.company_id
        ).with_for_update()
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Documento não encontrado.")
    if document.status != DocumentStatus.extracted:
        raise HTTPException(status_code=409, detail="Processe e confira o documento antes.")

    entry = service.entry_from_document_fields(db, document, access.user.id, data.kind)
    _audit(db, access, "financial_entry.created_from_document", "document", document.id,
           {"entry_id": entry.id})
    db.commit()
    return _entries_out(db, [entry])[0]


# ------------------------------------------------------------ baixas

def _settlement(db, access, settlement_id, lock=False):
    query = (
        select(FinancialSettlement, FinancialEntry)
        .join(FinancialEntry, FinancialEntry.id == FinancialSettlement.entry_id)
        .where(
            FinancialSettlement.id == settlement_id,
            FinancialEntry.company_id == access.company_id,
        )
    )
    if lock:
        query = query.with_for_update()
    row = db.execute(query).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Baixa não encontrada.")
    return row


@router.post("/settlements/suggest", response_model=list[SettlementOut])
def suggest_settlements(
    data: SettlementSuggestIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Compara contas em aberto com os extratos e sugere as baixas."""

    created = service.suggest_settlements(
        db, access.company_id, access.user.id, data.entry_ids if data else None
    )
    _audit(db, access, "settlement.suggested", "company", access.company_id,
           {"suggestions": len(created)})
    db.commit()
    return created


@router.get("/settlements", response_model=list[SettlementOut])
def list_settlements(
    status: str | None = Query(default=None, pattern="^(suggested|confirmed|rejected)$"),
    entry_id: uuid.UUID | None = None,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    query = (
        select(FinancialSettlement)
        .join(FinancialEntry, FinancialEntry.id == FinancialSettlement.entry_id)
        .where(FinancialEntry.company_id == access.company_id)
    )
    if status:
        query = query.where(FinancialSettlement.status == status)
    if entry_id:
        query = query.where(FinancialSettlement.entry_id == entry_id)
    return db.scalars(query.order_by(FinancialSettlement.created_at.desc()).limit(500)).all()


def _review(db, access, settlement_id, approve: bool, note):
    settlement, entry = _settlement(db, access, settlement_id, lock=True)
    if settlement.status != "suggested":
        raise HTTPException(status_code=409, detail="Esta baixa já foi revisada.")

    if approve:
        service.apply_settlement(db, settlement, entry)
    settlement.status = "confirmed" if approve else "rejected"
    settlement.reviewed_by = access.user.id
    settlement.reviewed_at = datetime.now(timezone.utc)

    _audit(db, access, f"settlement.{'confirmed' if approve else 'rejected'}",
           "financial_settlement", settlement.id,
           {"entry_id": entry.id, "transaction_id": settlement.transaction_id,
            "amount": settlement.amount, "note": note})
    db.commit()
    db.refresh(settlement)
    return settlement


@router.post("/settlements/{settlement_id}/confirm", response_model=SettlementOut)
def confirm_settlement(
    settlement_id: uuid.UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return _review(db, access, settlement_id, True, data.note if data else None)


@router.post("/settlements/{settlement_id}/reject", response_model=SettlementOut)
def reject_settlement(
    settlement_id: uuid.UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    return _review(db, access, settlement_id, False, data.note if data else None)


@router.post("/settlements/{settlement_id}/reverse", response_model=SettlementOut)
def reverse_settlement(
    settlement_id: uuid.UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Estorna uma baixa confirmada (a conta volta a ficar em aberto)."""

    settlement, entry = _settlement(db, access, settlement_id, lock=True)
    if settlement.status != "confirmed":
        raise HTTPException(status_code=409, detail="Somente baixas confirmadas podem ser estornadas.")
    settlement.status = "rejected"
    settlement.reviewed_by = access.user.id
    settlement.reviewed_at = datetime.now(timezone.utc)
    service.revert_settlement(entry, settlement, db)
    _audit(db, access, "settlement.reversed", "financial_settlement", settlement.id,
           {"entry_id": entry.id, "amount": settlement.amount, "note": data.note if data else None})
    db.commit()
    db.refresh(settlement)
    return settlement


@router.post("/entries/{entry_id}/settle", response_model=SettlementOut, status_code=201)
def settle_entry(
    entry_id: uuid.UUID,
    data: ManualSettlementIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Baixa manual (com ou sem transacao bancaria vinculada)."""

    entry = _entry(db, access, entry_id, lock=True)
    if entry.status in ("paid", "cancelled"):
        raise HTTPException(status_code=409, detail="Conta já paga ou cancelada.")

    if data.transaction_id:
        tx = db.scalar(
            select(Transaction)
            .join(Document, Document.id == Transaction.document_id)
            .where(
                Transaction.id == data.transaction_id,
                Document.company_id == access.company_id,
                Document.source == DocumentSource.bank,
            )
        )
        if tx is None:
            raise HTTPException(status_code=422, detail="Transação bancária não encontrada nesta empresa.")
        used = service.used_amount_by_transaction(db, [tx.id]).get(tx.id, 0)
        if abs(tx.amount) - used < data.amount:
            raise HTTPException(status_code=422, detail="A transação não tem saldo suficiente para esta baixa.")

    settlement = FinancialSettlement(
        entry_id=entry.id,
        transaction_id=data.transaction_id,
        amount=data.amount,
        settled_at=data.settled_at,
        status="confirmed",
        explanation=(data.note or "Baixa manual.")[:1000],
        created_by=access.user.id,
        reviewed_by=access.user.id,
        reviewed_at=datetime.now(timezone.utc),
    )
    service.apply_settlement(db, settlement, entry)
    db.add(settlement)
    db.flush()
    _audit(db, access, "settlement.manual", "financial_settlement", settlement.id,
           {"entry_id": entry.id, "amount": data.amount, "transaction_id": data.transaction_id})
    db.commit()
    db.refresh(settlement)
    return settlement
