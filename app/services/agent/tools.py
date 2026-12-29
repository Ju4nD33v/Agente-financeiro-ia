"""
Consultas (somente leitura) que fundamentam as respostas do agente.

Cada ferramenta devolve dados do banco da empresa em formato simples. O
agente so pode responder com o que estas funcoes devolvem: nada aqui
altera registros, e os dados da Receita Federal sao apenas lidos.
"""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    DocumentSource,
    FinancialEntry,
    FiscalFinding,
    MatchStatus,
    Reconciliation,
    ReconciliationMatch,
    ReconciliationStatus,
    TaxRecord,
    Transaction,
)
from app.services.financial import service as financial
from app.services.reconciliation_states import (
    CONFIRMED_STATUSES, REVIEW_STATUSES, transaction_ids_by_status,
)


MAX_ROWS = 20


def _money(value) -> str:
    return str(Decimal(value or 0).quantize(Decimal("0.01")))


def _month_bounds(reference: date, offset: int = 0) -> tuple[date, date]:
    index = reference.year * 12 + reference.month - 1 + offset
    start = date(index // 12, index % 12 + 1, 1)
    nxt = date((index + 1) // 12, (index + 1) % 12 + 1, 1)
    return start, nxt - timedelta(days=1)


def _parse_month(value: str | None) -> date:
    if value:
        try:
            year, month = map(int, str(value)[:7].split("-"))
            return date(year, month, 1)
        except ValueError:
            pass
    return financial.today().replace(day=1)


def monthly_reconciliation_rate(db: Session, company, month=None, **_) -> dict:
    """Usa a mesma definição e o mesmo recorte do dashboard."""
    from app.services.reports.builders import bank_reconciliation_metrics

    reference = _parse_month(month)
    start, end = _month_bounds(reference)
    if start <= financial.today() <= end:
        end = financial.today()
    return {"month": start.strftime("%Y-%m"),
            **bank_reconciliation_metrics(db, company.id, start, end)}


def unreconciled_transactions(db: Session, company, source: str | None = None, **_) -> dict:
    confirmed = transaction_ids_by_status(company.id, CONFIRMED_STATUSES)
    sources = [DocumentSource(source)] if source in ("bank", "accounting") else [DocumentSource.bank, DocumentSource.accounting]
    base = (
        select(Transaction, Document.source)
        .join(Document, Document.id == Transaction.document_id)
        .where(Document.company_id == company.id, Document.source.in_(sources),
               Transaction.id.not_in(confirmed))
    )
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    amount = db.scalar(select(func.coalesce(func.sum(func.abs(base.subquery().c.amount)), 0)))
    rows = db.execute(base.order_by(Transaction.transaction_date.desc()).limit(MAX_ROWS)).all()
    return {
        "total": total,
        "total_amount_abs": _money(amount),
        "items": [
            {"date": t.transaction_date.isoformat(), "description": t.description,
             "amount": _money(t.amount), "source": s.value}
            for t, s in rows
        ],
    }


def reconciliation_divergences(db: Session, company, **_) -> dict:
    rows = db.execute(
        select(ReconciliationMatch)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatch.reconciliation_id)
        .where(
            Reconciliation.company_id == company.id,
            Reconciliation.status == ReconciliationStatus.completed,
            ReconciliationMatch.status.in_(REVIEW_STATUSES),
        )
        .order_by(ReconciliationMatch.created_at.desc())
        .limit(MAX_ROWS)
    ).scalars().all()
    fiscal = db.scalars(
        select(FiscalFinding).where(
            FiscalFinding.company_id == company.id, FiscalFinding.status == "open",
            FiscalFinding.finding_type == "amount_mismatch",
        ).limit(MAX_ROWS)
    ).all()
    return {
        "reconciliation_pending_review": [
            {"status": m.status.value, "confidence": _money(m.confidence) if m.confidence is not None else None,
             "explanation": m.explanation}
            for m in rows
        ],
        "fiscal_amount_mismatches": [
            {"title": f.title, "difference": _money(f.difference), "explanation": f.explanation} for f in fiscal
        ],
    }


def _findings(db, company, types) -> list[dict]:
    return [
        {"type": f.finding_type, "severity": f.severity, "title": f.title, "explanation": f.explanation,
         "amount": _money(f.amount) if f.amount is not None else None,
         "date": f.reference_date.isoformat() if f.reference_date else None}
        for f in db.scalars(
            select(FiscalFinding).where(
                FiscalFinding.company_id == company.id, FiscalFinding.status == "open",
                FiscalFinding.finding_type.in_(types),
            ).order_by(FiscalFinding.reference_date.desc()).limit(MAX_ROWS)
        )
    ]


def payments_without_invoice(db: Session, company, **_) -> dict:
    items = _findings(db, company, ("payment_without_invoice", "receipt_without_invoice"))
    return {"total": len(items), "items": items,
            "note": "Baseado na última conciliação fiscal executada."}


def invoices_without_payment(db: Session, company, **_) -> dict:
    items = _findings(db, company, ("invoice_without_payment",))
    return {"total": len(items), "items": items}


def cbs_status(db: Session, company, **_) -> dict:
    open_debits = db.scalars(
        select(TaxRecord).where(
            TaxRecord.company_id == company.id, TaxRecord.tax == "cbs",
            TaxRecord.record_type == "debit", TaxRecord.status.in_(("open", "partially_paid")),
        ).order_by(TaxRecord.due_date)
    ).all()
    last_sync = db.scalar(
        select(func.max(TaxRecord.synced_at)).where(TaxRecord.company_id == company.id, TaxRecord.tax == "cbs")
    )
    return {
        "open_debits": [
            {"external_id": r.external_id, "period": r.period.strftime("%Y-%m"), "amount": _money(r.amount),
             "due_date": r.due_date.isoformat() if r.due_date else None}
            for r in open_debits[:MAX_ROWS]
        ],
        "open_total": _money(sum((Decimal(r.amount) for r in open_debits), Decimal(0))),
        "findings": _findings(db, company, ("cbs_debit_overdue", "cbs_payment_not_in_bank", "cbs_document_divergence")),
        "last_sync_at": last_sync.isoformat() if last_sync else None,
        "note": "Dados consultados na Apuração Assistida da CBS; não substituem a apuração oficial.",
    }


def entries_due(db: Session, company, days: int = 7, kind: str | None = None, **_) -> dict:
    days = max(0, min(int(days or 7), 365))
    reference = financial.today()
    query = select(FinancialEntry).where(
        FinancialEntry.company_id == company.id,
        FinancialEntry.status.in_(("open", "partial")),
        FinancialEntry.due_date >= reference,
        FinancialEntry.due_date <= reference + timedelta(days=days),
    )
    if kind in ("payable", "receivable"):
        query = query.where(FinancialEntry.kind == kind)
    entries = db.scalars(query.order_by(FinancialEntry.due_date)).all()
    return {
        "days": days,
        "total": len(entries),
        "total_amount": _money(sum((financial.open_balance(e) for e in entries), Decimal(0))),
        "items": [
            {"kind": e.kind, "description": e.description, "due_date": e.due_date.isoformat(),
             "open_amount": _money(financial.open_balance(e))}
            for e in entries[:MAX_ROWS]
        ],
    }


def overdue_entries(db: Session, company, kind: str | None = None, **_) -> dict:
    reference = financial.today()
    query = select(FinancialEntry).where(
        FinancialEntry.company_id == company.id,
        FinancialEntry.status.in_(("open", "partial")),
        FinancialEntry.due_date < reference,
    )
    if kind in ("payable", "receivable"):
        query = query.where(FinancialEntry.kind == kind)
    entries = db.scalars(query.order_by(FinancialEntry.due_date)).all()
    return {
        "total": len(entries),
        "total_amount": _money(sum((financial.open_balance(e) for e in entries), Decimal(0))),
        "items": [
            {"kind": e.kind, "description": e.description, "due_date": e.due_date.isoformat(),
             "days_late": (reference - e.due_date).days, "open_amount": _money(financial.open_balance(e))}
            for e in entries[:MAX_ROWS]
        ],
    }


def _bank_totals(db, company, start: date, end: date) -> dict:
    row = db.execute(
        select(
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount > 0), 0),
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount < 0), 0),
            func.count(Transaction.id),
        )
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == company.id, Document.source == DocumentSource.bank,
            Transaction.transaction_date >= start, Transaction.transaction_date <= end,
        )
    ).one()
    inflow, outflow, count = Decimal(row[0]), Decimal(row[1]), row[2]
    return {"inflow": _money(inflow), "outflow": _money(abs(outflow)), "net": _money(inflow + outflow),
            "transactions": count}


def month_comparison(db: Session, company, month: str | None = None, **_) -> dict:
    reference = _parse_month(month)
    current = _month_bounds(reference)
    previous = _month_bounds(reference, -1)
    now = _bank_totals(db, company, *current)
    before = _bank_totals(db, company, *previous)

    def variation(a, b):
        a, b = Decimal(a), Decimal(b)
        return None if b == 0 else _money((a - b) / b * 100)

    return {
        "month": current[0].strftime("%Y-%m"),
        "previous_month": previous[0].strftime("%Y-%m"),
        "current": now,
        "previous": before,
        "variation_percent": {
            "inflow": variation(now["inflow"], before["inflow"]),
            "outflow": variation(now["outflow"], before["outflow"]),
        },
    }


def duplicate_transactions(db: Session, company, **_) -> dict:
    groups = db.execute(
        select(
            Transaction.transaction_date, Transaction.amount, func.lower(Transaction.description),
            func.count(Transaction.id), Document.source,
        )
        .join(Document, Document.id == Transaction.document_id)
        .where(Document.company_id == company.id,
               Document.source.in_([DocumentSource.bank, DocumentSource.accounting]))
        .group_by(Transaction.transaction_date, Transaction.amount,
                  func.lower(Transaction.description), Document.source)
        .having(func.count(Transaction.id) > 1)
        .order_by(Transaction.transaction_date.desc())
        .limit(MAX_ROWS)
    ).all()
    flagged = db.scalar(
        select(func.count(ReconciliationMatch.id))
        .join(Reconciliation, Reconciliation.id == ReconciliationMatch.reconciliation_id)
        .where(Reconciliation.company_id == company.id, ReconciliationMatch.status == MatchStatus.duplicate)
    )
    return {
        "groups": [
            {"date": d.isoformat(), "amount": _money(a), "description": desc, "occurrences": n, "source": s.value}
            for d, a, desc, n, s in groups
        ],
        "flagged_in_reconciliations": flagged or 0,
        "note": "Lançamentos iguais (data, valor e descrição) podem ser legítimos; confira antes de excluir.",
    }


def recurring_expenses(db: Session, company, **_) -> dict:
    return {"items": financial.recurring_expenses(db, company.id)[:MAX_ROWS]}


def financial_overview(db: Session, company, **_) -> dict:
    return financial.summary(db, company.id)


TOOLS = {
    "monthly_reconciliation_rate": (
        monthly_reconciliation_rate, "Taxa de conciliação confirmada e transações do extrato no mês.",
        {"month": {"type": ["string", "null"]}},
    ),
    "unreconciled_transactions": (
        unreconciled_transactions,
        "Transações de extrato ou contabilidade ainda não conciliadas.",
        {"source": {"type": ["string", "null"], "enum": ["bank", "accounting", None]}},
    ),
    "reconciliation_divergences": (
        reconciliation_divergences,
        "Pares com divergência ou pendentes de revisão e notas com valor diferente do pago.", {},
    ),
    "payments_without_invoice": (
        payments_without_invoice, "Pagamentos e recebimentos sem nota fiscal correspondente.", {},
    ),
    "invoices_without_payment": (
        invoices_without_payment, "Notas fiscais vencidas sem pagamento ou recebimento no banco.", {},
    ),
    "cbs_status": (
        cbs_status, "Débitos de CBS em aberto e pendências tributárias (somente consulta).", {},
    ),
    "entries_due": (
        entries_due, "Contas a pagar/receber que vencem nos próximos N dias.",
        {"days": {"type": "integer"},
         "kind": {"type": ["string", "null"], "enum": ["payable", "receivable", None]}},
    ),
    "overdue_entries": (
        overdue_entries, "Contas a pagar/receber vencidas.",
        {"kind": {"type": ["string", "null"], "enum": ["payable", "receivable", None]}},
    ),
    "month_comparison": (
        month_comparison, "Entradas e saídas do extrato no mês (AAAA-MM) comparadas ao mês anterior.",
        {"month": {"type": ["string", "null"]}},
    ),
    "duplicate_transactions": (
        duplicate_transactions, "Lançamentos possivelmente duplicados.", {},
    ),
    "recurring_expenses": (
        recurring_expenses, "Despesas recorrentes identificadas no extrato.", {},
    ),
    "financial_overview": (
        financial_overview, "Resumo de contas a pagar e a receber, atrasos e alertas.", {},
    ),
}


def openai_tool_definitions() -> list[dict]:
    definitions = []
    for name, (_, description, properties) in TOOLS.items():
        definitions.append({
            "type": "function",
            "name": name,
            "description": description,
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        })
    return definitions


def run_tool(db: Session, company, name: str, arguments: dict | None = None) -> dict:
    if name not in TOOLS:
        raise KeyError(name)
    function = TOOLS[name][0]
    clean = {k: v for k, v in (arguments or {}).items() if v is not None}
    return function(db, company, **clean)
