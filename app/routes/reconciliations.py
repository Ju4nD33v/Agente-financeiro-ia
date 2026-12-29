
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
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
    ManualMatchIn,
    OpenItemOut,
)
from app.permissions import CompanyAccess, company_member, company_viewer
from app.services.reconciliation_engine import (
    LOCKED_STATUSES,
    execute_reconciliation,
    locked_transaction_ids,
)
from app.models import ReconciliationStatus


# Pendentes de decisao humana: podem ser aprovados ou rejeitados (P6).
REVIEWABLE_STATUSES = (MatchStatus.suggested, MatchStatus.probable, MatchStatus.divergent)
# Ja confirmados: podem ser desfeitos.
UNDOABLE_STATUSES = (MatchStatus.exact, MatchStatus.approved, MatchStatus.manual)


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
        rerun=data.rerun,
        accounting_sign=data.accounting_sign,
    )


@router.get("/open-items", response_model=list[OpenItemOut])
def list_open_items(
    source: str | None = Query(default=None, pattern="^(bank|accounting)$"),
    date_from: date | None = None,
    date_to: date | None = None,
    bank_account_id: UUID | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """
    Transacoes ainda nao conciliadas (sem par, ambiguas, rejeitadas ou
    nunca conciliadas), de todos os documentos processados da empresa.
    """

    query = (
        select(Transaction, Document.source)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == access.company_id,
            Document.source.in_([DocumentSource.bank, DocumentSource.accounting]),
        )
    )
    if source:
        query = query.where(Document.source == source)
    if date_from:
        query = query.where(Transaction.transaction_date >= date_from)
    if date_to:
        query = query.where(Transaction.transaction_date <= date_to)
    if bank_account_id:
        query = query.where(Document.bank_account_id == bank_account_id)

    locked_subquery = (
        select(ReconciliationMatchItem.transaction_id)
        .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatchItem.reconciliation_id)
        .where(
            Reconciliation.company_id == access.company_id,
            Reconciliation.status == ReconciliationStatus.completed,
            ReconciliationMatch.status.in_(LOCKED_STATUSES),
        )
    )
    query = query.where(Transaction.id.not_in(locked_subquery))

    rows = db.execute(
        query.order_by(Transaction.transaction_date, Transaction.row_number).limit(limit)
    ).all()

    last_status = {}
    ids = [t.id for t, _ in rows]
    if ids:
        for transaction_id, status_value in db.execute(
            select(ReconciliationMatchItem.transaction_id, ReconciliationMatch.status)
            .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
            .where(ReconciliationMatchItem.transaction_id.in_(ids))
            .order_by(ReconciliationMatch.created_at)
        ).all():
            last_status[transaction_id] = status_value.value

    return [
        {
            "id": t.id,
            "document_id": t.document_id,
            "source": source_value.value,
            "transaction_date": t.transaction_date,
            "description": t.description,
            "amount": t.amount,
            "counterparty_name": t.counterparty_name,
            "counterparty_document": t.counterparty_document,
            "last_status": last_status.get(t.id),
        }
        for t, source_value in rows
    ]


def _has_items():
    # Uma revisão substituída pelo vínculo manual permanece no histórico de auditoria.
    return select(ReconciliationMatchItem.id).where(
        ReconciliationMatchItem.match_id == ReconciliationMatch.id
    ).exists()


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
            .where(ReconciliationMatch.reconciliation_id.in_(ids), _has_items())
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
    access: CompanyAccess = Depends(company_viewer),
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
    access: CompanyAccess = Depends(company_viewer),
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
    status: list[MatchStatus] | None = Query(default=None),
    access: CompanyAccess = Depends(company_viewer),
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

    matches_query = db.query(ReconciliationMatch).filter(
        ReconciliationMatch.reconciliation_id == reconciliation_id, _has_items()
    )

    if status:
        matches_query = matches_query.filter(ReconciliationMatch.status.in_(status))

    matches = matches_query.order_by(ReconciliationMatch.created_at.asc()).all()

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
    undo: bool = False,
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

    allowed = UNDOABLE_STATUSES if new_status == MatchStatus.rejected and undo else REVIEWABLE_STATUSES

    if match.status not in allowed:
        raise HTTPException(
            status_code=409,
            detail=(
                "Somente conciliações confirmadas podem ser desfeitas."
                if undo else
                "Esta sugestão já foi revisada ou não está pendente."
            ),
        )

    previous_status = match.status
    match.status = new_status
    match.reviewed_by = access.user.id
    match.reviewed_at = datetime.now(timezone.utc)
    match.review_note = note

    record_event(
        db,
        action="match.undone" if undo else f"match.{new_status.value}",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=company_id,
        entity_type="reconciliation_match",
        entity_id=match.id,
        details={
            "reconciliation_id": reconciliation_id,
            "previous_status": getattr(previous_status, "value", previous_status),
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


@router.post(
    "/{reconciliation_id}/matches/{match_id}/undo",
    response_model=ReconciliationMatchOut,
)
def undo_match(
    reconciliation_id: UUID,
    match_id: UUID,
    data: ReviewDecisionIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """
    Desfaz uma conciliacao confirmada (exata, aprovada ou manual).
    As transacoes voltam a ficar pendentes para nova conciliacao.
    """
    return update_suggestion_status(
        reconciliation_id=reconciliation_id,
        match_id=match_id,
        access=access,
        new_status=MatchStatus.rejected,
        db=db,
        note=data.note if data else None,
        undo=True,
    )


@router.post(
    "/{reconciliation_id}/manual-match",
    response_model=ReconciliationMatchOut,
    status_code=201,
)
def create_manual_match(
    reconciliation_id: UUID,
    data: ManualMatchIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """
    Conciliacao manual entre transacoes pendentes da execucao
    (inclui 1:N e N:1, ex.: um pagamento que quita varias notas).
    """

    reconciliation = db.scalar(
        select(Reconciliation)
        .where(
            Reconciliation.id == reconciliation_id,
            Reconciliation.company_id == access.company_id,
        )
        .with_for_update()
    )

    if reconciliation is None:
        raise HTTPException(status_code=404, detail="Conciliação não encontrada.")

    if reconciliation.status != ReconciliationStatus.completed:
        raise HTTPException(status_code=409, detail="A execução não está concluída.")

    bank_ids = set(data.bank_transaction_ids)
    accounting_ids = set(data.accounting_transaction_ids)

    if len(bank_ids) != len(data.bank_transaction_ids) or len(accounting_ids) != len(data.accounting_transaction_ids):
        raise HTTPException(status_code=422, detail="Transações repetidas na lista.")

    transactions = db.scalars(
        select(Transaction).where(Transaction.id.in_(bank_ids | accounting_ids))
    ).all()
    by_id = {t.id: t for t in transactions}

    expected_documents = {
        **{tid: reconciliation.bank_document_id for tid in bank_ids},
        **{tid: reconciliation.accounting_document_id for tid in accounting_ids},
    }
    for tid, document_id in expected_documents.items():
        if tid not in by_id or by_id[tid].document_id != document_id:
            raise HTTPException(
                status_code=422,
                detail="Todas as transações devem pertencer aos documentos desta conciliação, no lado correto.",
            )

    if locked_transaction_ids(db, access.company_id, list(by_id)):
        raise HTTPException(
            status_code=409,
            detail="Uma ou mais transações já estão conciliadas ou em revisão.",
        )

    bank_total = sum(Decimal(by_id[t].amount) for t in bank_ids)
    accounting_total = sum(Decimal(by_id[t].amount) for t in accounting_ids)
    difference = abs(bank_total) - abs(accounting_total)

    if (bank_total > 0) != (accounting_total > 0) and bank_total != -accounting_total:
        # Aceita a convencao invertida do arquivo contabil (soma oposta).
        same_sign = False
    else:
        same_sign = True

    if difference != 0 and not data.allow_difference:
        raise HTTPException(
            status_code=422,
            detail=(
                f"As somas não conferem: extrato {bank_total:.2f} x contábil {accounting_total:.2f}. "
                "Para conciliar mesmo assim, envie allow_difference=true com a justificativa."
            ),
        )

    # Remove as transacoes dos resultados pendentes desta execucao
    # (sem par, ambiguas, rejeitadas); o historico fica na auditoria.
    previous_matches = db.execute(
        select(ReconciliationMatchItem.match_id, ReconciliationMatch.status)
        .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
        .where(
            ReconciliationMatchItem.reconciliation_id == reconciliation_id,
            ReconciliationMatchItem.transaction_id.in_(list(by_id)),
        )
    ).all()

    db.execute(
        delete(ReconciliationMatchItem).where(
            ReconciliationMatchItem.reconciliation_id == reconciliation_id,
            ReconciliationMatchItem.transaction_id.in_(list(by_id)),
        )
    )

    for match_id, status_value in previous_matches:
        remaining = db.scalar(
            select(func.count()).select_from(ReconciliationMatchItem)
            .where(ReconciliationMatchItem.match_id == match_id)
        )
        if not remaining and status_value in (MatchStatus.unmatched, MatchStatus.duplicate):
            db.execute(delete(ReconciliationMatch).where(ReconciliationMatch.id == match_id))

    now = datetime.now(timezone.utc)
    match = ReconciliationMatch(
        reconciliation_id=reconciliation_id,
        status=MatchStatus.manual,
        confidence=None,
        rule="manual" if len(bank_ids) == len(accounting_ids) == 1 else f"manual_{len(bank_ids)}_to_{len(accounting_ids)}",
        explanation=(
            f"Conciliação manual: {len(bank_ids)} lançamento(s) do extrato x "
            f"{len(accounting_ids)} contábil(is). Total {abs(bank_total):.2f}"
            + (f"; diferença {difference:.2f}." if difference else ".")
            + ("" if same_sign else " Sinais opostos entre os arquivos.")
        )[:1000],
        reviewed_by=access.user.id,
        reviewed_at=now,
        review_note=data.note,
    )
    db.add(match)
    db.flush()

    for tid in list(bank_ids) + list(accounting_ids):
        db.add(ReconciliationMatchItem(
            reconciliation_id=reconciliation_id, match_id=match.id, transaction_id=tid,
        ))

    record_event(
        db,
        action="match.manual",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type="reconciliation_match",
        entity_id=match.id,
        details={
            "reconciliation_id": reconciliation_id,
            "bank_transaction_ids": sorted(map(str, bank_ids)),
            "accounting_transaction_ids": sorted(map(str, accounting_ids)),
            "difference": difference,
            "note": data.note,
        },
    )

    db.commit()
    db.refresh(match)
    return match
