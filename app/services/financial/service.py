"""
Regras de contas a pagar/receber.

- Saldo em aberto = valor - soma das baixas confirmadas.
- Status gravado: open, partial, paid, cancelled. "Vencida" e calculado
  (vencimento anterior a hoje com saldo em aberto).
- O motor de baixas sugere a transacao bancaria que quita cada conta;
  a baixa so vale depois de confirmada por uma pessoa.
"""

import uuid
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models import (
    Counterparty,
    Document,
    DocumentSource,
    FinancialEntry,
    FinancialSettlement,
    FiscalDocument,
    Transaction,
)
from app.services.reconciliation_rules import (
    description_similarity,
    normalize_description,
    significant_tokens,
)


ZERO = Decimal("0.00")
# Janela para procurar o pagamento em relacao ao vencimento.
DAYS_BEFORE_DUE = 15
DAYS_AFTER_DUE = 45
SUGGESTION_THRESHOLD = Decimal("60")


def money_to_str(value):
    """Valores monetarios como texto ("1234.50"), como nas demais respostas."""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, dict):
        return {k: money_to_str(v) for k, v in value.items()}
    if isinstance(value, list):
        return [money_to_str(v) for v in value]
    return value


def today() -> date:
    return datetime.now(timezone.utc).date()


def open_balance(entry: FinancialEntry) -> Decimal:
    return (Decimal(entry.amount) - Decimal(entry.paid_amount or 0)).quantize(Decimal("0.01"))


def is_overdue(entry: FinancialEntry, reference: date | None = None) -> bool:
    reference = reference or today()
    return entry.status in ("open", "partial") and entry.due_date < reference


def entry_out(entry: FinancialEntry, counterparty: Counterparty | None = None) -> dict:
    balance = Decimal("0.00") if entry.status == "cancelled" else open_balance(entry)
    reference = today()
    days_late = None
    if entry.status == "paid" and entry.paid_at and entry.paid_at > entry.due_date:
        days_late = (entry.paid_at - entry.due_date).days
    elif is_overdue(entry, reference):
        days_late = (reference - entry.due_date).days

    return {
        "id": entry.id,
        "company_id": entry.company_id,
        "kind": entry.kind,
        "counterparty_id": entry.counterparty_id,
        "counterparty_name": counterparty.name if counterparty else None,
        "description": entry.description,
        "category": entry.category,
        "amount": entry.amount,
        "paid_amount": entry.paid_amount,
        "open_balance": balance,
        "issue_date": entry.issue_date,
        "due_date": entry.due_date,
        "paid_at": entry.paid_at,
        "status": entry.status,
        "overdue": is_overdue(entry, reference),
        "days_late": days_late,
        "paid_late": bool(entry.status == "paid" and days_late),
        "fiscal_document_id": entry.fiscal_document_id,
        "source_document_id": entry.source_document_id,
        "installment_number": entry.installment_number,
        "recurrence": entry.recurrence,
        "recurrence_group_id": entry.recurrence_group_id,
        "notes": entry.notes,
        "created_at": entry.created_at,
    }


def add_period(start: date, recurrence: str, steps: int) -> date:
    if recurrence == "weekly":
        return start + timedelta(weeks=steps)
    if recurrence == "yearly":
        year = start.year + steps
        return start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1]))
    month_index = start.month - 1 + steps
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def refresh_status(entry: FinancialEntry) -> None:
    if entry.status == "cancelled":
        return
    paid = Decimal(entry.paid_amount or 0)
    if paid <= 0:
        entry.status = "open"
        entry.paid_at = None
    elif paid >= Decimal(entry.amount):
        entry.status = "paid"
    else:
        entry.status = "partial"


def find_or_create_counterparty(
    db: Session, company_id, *, name: str | None, document: str | None, kind: str
) -> Counterparty | None:
    if not name and not document:
        return None

    counterparty = None
    if document:
        counterparty = db.scalar(
            select(Counterparty).where(
                Counterparty.company_id == company_id, Counterparty.document == document
            )
        )
    if counterparty is None and name:
        counterparty = db.scalar(
            select(Counterparty).where(
                Counterparty.company_id == company_id,
                func.lower(Counterparty.name) == name.strip().lower(),
                Counterparty.document.is_(None) if not document else Counterparty.document == document,
            )
        )

    if counterparty is None:
        counterparty = Counterparty(
            company_id=company_id,
            name=(name or document)[:200],
            document=document,
            kind=kind,
        )
        db.add(counterparty)
        db.flush()
    elif counterparty.kind != kind and counterparty.kind != "both":
        counterparty.kind = "both"

    return counterparty


# ------------------------------------------------------------ a partir de documentos

def entries_from_fiscal_document(db: Session, fiscal: FiscalDocument, user_id) -> list[FinancialEntry]:
    """NF de entrada -> contas a pagar; NF de saida -> contas a receber (uma por parcela)."""

    if fiscal.direction == "unrelated":
        raise HTTPException(
            status_code=422,
            detail="A nota fiscal não tem a empresa como emitente nem como destinatária.",
        )
    if fiscal.status == "cancelled":
        raise HTTPException(status_code=422, detail="Nota fiscal cancelada.")

    existing = db.scalar(
        select(func.count(FinancialEntry.id)).where(
            FinancialEntry.fiscal_document_id == fiscal.id,
            FinancialEntry.status != "cancelled",
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="Já existem contas geradas para esta nota fiscal.")

    kind = "payable" if fiscal.direction == "inbound" else "receivable"
    if kind == "payable":
        name, document = fiscal.issuer_name, fiscal.issuer_document
    else:
        name, document = fiscal.recipient_name, fiscal.recipient_document

    counterparty = find_or_create_counterparty(
        db, fiscal.company_id, name=name, document=document,
        kind="supplier" if kind == "payable" else "customer",
    )

    installments = fiscal.installments or []
    base_date = fiscal.issue_date or today()
    if not installments:
        installments = [{"number": None, "due_date": (base_date + timedelta(days=30)).isoformat(),
                         "amount": str(fiscal.total_amount)}]

    label = {"nfe": "NF-e", "nfce": "NFC-e", "nfse": "NFS-e"}.get(fiscal.model, "NF")
    entries = []
    for item in installments:
        due = date.fromisoformat(item["due_date"]) if item.get("due_date") else base_date + timedelta(days=30)
        entry = FinancialEntry(
            company_id=fiscal.company_id,
            kind=kind,
            counterparty_id=counterparty.id if counterparty else None,
            description=f"{label} {fiscal.number or ''} {name or ''}".strip()[:300],
            amount=Decimal(str(item["amount"])),
            issue_date=fiscal.issue_date,
            due_date=due,
            status="open",
            fiscal_document_id=fiscal.id,
            source_document_id=fiscal.document_id,
            installment_number=item.get("number"),
            recurrence="none",
            created_by=user_id,
        )
        db.add(entry)
        entries.append(entry)
    db.flush()
    return entries


def entry_from_document_fields(db: Session, document: Document, user_id, kind: str) -> FinancialEntry:
    """Boleto/comprovante/documento conferido -> conta (sugestao confirmada pelo usuario)."""

    fields = (document.extracted_data or {}).get("fields") or {}
    if not fields.get("amount"):
        raise HTTPException(status_code=422, detail="O documento não possui valor identificado.")

    due = fields.get("due_date") or fields.get("payment_date") or fields.get("issue_date")
    if not due:
        raise HTTPException(status_code=422, detail="O documento não possui vencimento identificado.")

    existing = db.scalar(
        select(func.count(FinancialEntry.id)).where(
            FinancialEntry.source_document_id == document.id,
            FinancialEntry.status != "cancelled",
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="Já existe conta gerada para este documento.")

    document_number = fields.get("payee_document") or fields.get("issuer_document") or fields.get("counterparty_document")
    counterparty = find_or_create_counterparty(
        db, document.company_id,
        name=fields.get("issuer_name") or fields.get("payee_name"),
        document=document_number,
        kind="supplier" if kind == "payable" else "customer",
    )

    labels = {"boleto": "Boleto", "payment_receipt": "Comprovante"}
    entry = FinancialEntry(
        company_id=document.company_id,
        kind=kind,
        counterparty_id=counterparty.id if counterparty else None,
        description=f"{labels.get(document.document_type, 'Documento')} {document.original_name}"[:300],
        amount=abs(Decimal(str(fields["amount"]))),
        due_date=date.fromisoformat(due),
        status="open",
        source_document_id=document.id,
        recurrence="none",
        notes=("Linha digitável: " + fields["digitable_line"]) if fields.get("digitable_line") else None,
        created_by=user_id,
    )
    db.add(entry)
    db.flush()
    return entry


# ------------------------------------------------------------ baixas

def used_amount_by_transaction(db: Session, transaction_ids) -> dict:
    if not transaction_ids:
        return {}
    rows = db.execute(
        select(FinancialSettlement.transaction_id, func.sum(FinancialSettlement.amount))
        .where(
            FinancialSettlement.transaction_id.in_(list(transaction_ids)),
            FinancialSettlement.status.in_(("confirmed", "suggested")),
        )
        .group_by(FinancialSettlement.transaction_id)
    ).all()
    return {tid: Decimal(total) for tid, total in rows}


def _score(entry: FinancialEntry, counterparty: Counterparty | None, tx: Transaction) -> tuple[Decimal, list[str]]:
    reasons = []
    score = Decimal("50")  # valor compativel ja e pre-condicao

    if counterparty and counterparty.document and tx.counterparty_document:
        if counterparty.document == tx.counterparty_document:
            score += 35
            reasons.append("mesmo CPF/CNPJ")
        elif counterparty.document[:8] == tx.counterparty_document[:8]:
            score += 25
            reasons.append("mesma raiz de CNPJ")
        else:
            score -= 30
            reasons.append("CPF/CNPJ diferente")
    else:
        names = " ".join(filter(None, [counterparty.name if counterparty else None, entry.description]))
        similarity = description_similarity(names, f"{tx.description} {tx.counterparty_name or ''}")
        if similarity >= 0.8:
            score += 30
            reasons.append("contraparte compatível")
        elif similarity >= 0.5:
            score += 15
            reasons.append("descrição parecida")

    distance = abs((tx.transaction_date - entry.due_date).days)
    if distance == 0:
        score += 15
        reasons.append("pago no vencimento")
    elif distance <= 3:
        score += 10
        reasons.append(f"{distance} dia(s) do vencimento")
    elif distance <= 10:
        score += 5
    else:
        score -= min(Decimal(distance) / 3, Decimal("20"))
        reasons.append(f"{distance} dias do vencimento")

    return max(ZERO, min(Decimal("100"), score)).quantize(Decimal("0.01")), reasons


def suggest_settlements(db: Session, company_id, user_id, entry_ids=None) -> list[FinancialSettlement]:
    """
    Para cada conta em aberto, procura a transacao bancaria que a quita:
    sinal correto (pagar = saida; receber = entrada), valor igual ao saldo
    (ou menor, como pagamento parcial, quando a contraparte e a mesma) e
    data proxima do vencimento. Cada transacao e usada uma vez.
    """

    query = select(FinancialEntry).where(
        FinancialEntry.company_id == company_id,
        FinancialEntry.status.in_(("open", "partial")),
    )
    if entry_ids:
        query = query.where(FinancialEntry.id.in_(entry_ids))
    entries = db.scalars(query.order_by(FinancialEntry.due_date)).all()
    if not entries:
        return []

    pending = {
        entry_id for (entry_id,) in db.execute(
            select(FinancialSettlement.entry_id).where(
                FinancialSettlement.status == "suggested",
                FinancialSettlement.entry_id.in_([e.id for e in entries]),
            )
        ).all()
    }
    entries = [e for e in entries if e.id not in pending]
    if not entries:
        return []

    start = min(e.due_date for e in entries) - timedelta(days=DAYS_BEFORE_DUE)
    end = max(e.due_date for e in entries) + timedelta(days=DAYS_AFTER_DUE)

    transactions = db.scalars(
        select(Transaction)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == company_id,
            Document.source == DocumentSource.bank,
            Transaction.transaction_date.between(start, end),
        )
    ).all()

    used = used_amount_by_transaction(db, [t.id for t in transactions])
    available = {
        t.id: abs(Decimal(t.amount)) - used.get(t.id, ZERO) for t in transactions
    }

    counterparties = {
        c.id: c for c in db.scalars(
            select(Counterparty).where(
                Counterparty.id.in_([e.counterparty_id for e in entries if e.counterparty_id])
            )
        ).all()
    }

    candidates = []
    for entry in entries:
        balance = open_balance(entry)
        counterparty = counterparties.get(entry.counterparty_id)
        for tx in transactions:
            amount = Decimal(tx.amount)
            if (entry.kind == "payable" and amount >= 0) or (entry.kind == "receivable" and amount <= 0):
                continue
            if not (entry.due_date - timedelta(days=DAYS_BEFORE_DUE) <= tx.transaction_date
                    <= entry.due_date + timedelta(days=DAYS_AFTER_DUE)):
                continue
            value = abs(amount)
            score, reasons = _score(entry, counterparty, tx)
            partial = False
            if value == balance:
                pass
            elif value < balance and "mesmo CPF/CNPJ" in reasons:
                partial = True
                score -= 10
                reasons.append("pagamento parcial")
            else:
                continue
            if score >= SUGGESTION_THRESHOLD:
                candidates.append((score, entry, tx, value, partial, reasons))

    candidates.sort(key=lambda c: (-c[0], c[1].due_date))
    used_entries = set()
    created = []
    for score, entry, tx, value, partial, reasons in candidates:
        if entry.id in used_entries or available.get(tx.id, ZERO) < value:
            continue
        used_entries.add(entry.id)
        available[tx.id] -= value
        late = (tx.transaction_date - entry.due_date).days
        explanation = (
            f"{'Pagamento' if entry.kind == 'payable' else 'Recebimento'} de {value:.2f} em "
            f"{tx.transaction_date.strftime('%d/%m/%Y')} ({', '.join(reasons)})."
            + (f" Realizado {late} dia(s) após o vencimento." if late > 0 else "")
        )
        settlement = FinancialSettlement(
            entry_id=entry.id,
            transaction_id=tx.id,
            amount=value,
            settled_at=tx.transaction_date,
            status="suggested",
            confidence=score,
            explanation=explanation[:1000],
            created_by=user_id,
        )
        db.add(settlement)
        created.append(settlement)

    db.flush()
    return created


def apply_settlement(db: Session, settlement: FinancialSettlement, entry: FinancialEntry) -> None:
    if Decimal(settlement.amount) > open_balance(entry):
        raise HTTPException(status_code=422, detail="A baixa excede o saldo em aberto da conta.")
    entry.paid_amount = Decimal(entry.paid_amount or 0) + Decimal(settlement.amount)
    entry.paid_at = max(filter(None, [entry.paid_at, settlement.settled_at]))
    refresh_status(entry)


def revert_settlement(entry: FinancialEntry, settlement: FinancialSettlement, db: Session) -> None:
    entry.paid_amount = max(ZERO, Decimal(entry.paid_amount or 0) - Decimal(settlement.amount))
    last = db.scalar(
        select(func.max(FinancialSettlement.settled_at)).where(
            FinancialSettlement.entry_id == entry.id,
            FinancialSettlement.status == "confirmed",
            FinancialSettlement.id != settlement.id,
        )
    )
    entry.paid_at = last
    refresh_status(entry)


# ------------------------------------------------------------ analises

def summary(db: Session, company_id, horizon_days: int = 7) -> dict:
    reference = today()
    entries = db.scalars(
        select(FinancialEntry).where(
            FinancialEntry.company_id == company_id,
            FinancialEntry.status.in_(("open", "partial")),
        )
    ).all()

    result = {
        kind: {
            "open_count": 0, "open_amount": ZERO,
            "overdue_count": 0, "overdue_amount": ZERO,
            "due_soon_count": 0, "due_soon_amount": ZERO,
            "partial_count": 0,
        }
        for kind in ("payable", "receivable")
    }
    for entry in entries:
        bucket = result[entry.kind]
        balance = open_balance(entry)
        bucket["open_count"] += 1
        bucket["open_amount"] += balance
        if entry.status == "partial":
            bucket["partial_count"] += 1
        if entry.due_date < reference:
            bucket["overdue_count"] += 1
            bucket["overdue_amount"] += balance
        elif entry.due_date <= reference + timedelta(days=horizon_days):
            bucket["due_soon_count"] += 1
            bucket["due_soon_amount"] += balance

    receivable = result["receivable"]
    total_receivable = receivable["open_amount"]
    receivable["delinquency_rate"] = (
        (receivable["overdue_amount"] / total_receivable * 100).quantize(Decimal("0.01"))
        if total_receivable else ZERO
    )

    alerts = []
    for kind, label in (("payable", "contas a pagar"), ("receivable", "contas a receber")):
        if result[kind]["overdue_count"]:
            alerts.append(f"{result[kind]['overdue_count']} {label} vencida(s): R$ {result[kind]['overdue_amount']:.2f}.")
        if result[kind]["due_soon_count"]:
            alerts.append(
                f"{result[kind]['due_soon_count']} {label} vencem nos próximos {horizon_days} dias: "
                f"R$ {result[kind]['due_soon_amount']:.2f}."
            )

    return money_to_str({"reference_date": reference, "horizon_days": horizon_days, **result, "alerts": alerts})


def recurring_expenses(db: Session, company_id, months: int = 6, min_occurrences: int = 3) -> list[dict]:
    """
    Despesas recorrentes no extrato: mesma contraparte/descricao em pelo
    menos `min_occurrences` meses diferentes, com valores parecidos (±15%).
    """

    since = today().replace(day=1) - timedelta(days=31 * months)
    rows = db.scalars(
        select(Transaction)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == company_id,
            Document.source == DocumentSource.bank,
            Transaction.amount < 0,
            Transaction.transaction_date >= since,
        )
    ).all()

    groups = defaultdict(list)
    for tx in rows:
        key = tx.counterparty_document or " ".join(sorted(significant_tokens(tx.description))) or normalize_description(tx.description)
        if key:
            groups[key].append(tx)

    existing = {
        normalize_description(d) for (d,) in db.execute(
            select(FinancialEntry.description).where(
                FinancialEntry.company_id == company_id,
                FinancialEntry.recurrence != "none",
            )
        ).all()
    }

    result = []
    for key, items in groups.items():
        by_month = {}
        for tx in sorted(items, key=lambda t: t.transaction_date):
            by_month[(tx.transaction_date.year, tx.transaction_date.month)] = tx
        if len(by_month) < min_occurrences:
            continue
        amounts = [abs(Decimal(t.amount)) for t in by_month.values()]
        average = sum(amounts) / len(amounts)
        if any(abs(a - average) > average * Decimal("0.15") for a in amounts):
            continue
        sample = list(by_month.values())[-1]
        days = sorted(t.transaction_date.day for t in by_month.values())
        result.append({
            "key": key,
            "description": sample.description,
            "counterparty_name": sample.counterparty_name,
            "counterparty_document": sample.counterparty_document,
            "months": len(by_month),
            "average_amount": average.quantize(Decimal("0.01")),
            "typical_day": days[len(days) // 2],
            "last_date": sample.transaction_date,
            "already_registered": normalize_description(sample.description) in existing,
        })

    return money_to_str(sorted(result, key=lambda r: -r["average_amount"]))
