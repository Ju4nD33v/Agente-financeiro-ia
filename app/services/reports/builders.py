"""
Indicadores do painel e relatorios gerenciais (Modulo 7).

Cada relatorio e montado como uma estrutura neutra (Report) e depois
exportado para JSON, PDF ou Excel (app/services/reports/export.py).
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    DocumentSource,
    FinancialEntry,
    FinancialSettlement,
    FiscalDocument,
    FiscalFinding,
    Integration,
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


ZERO = Decimal("0")
CENT = Decimal("0.01")

STATUS_LABELS = {
    "exact": "Exata", "probable": "Provável", "divergent": "Divergente", "unmatched": "Sem par",
    "duplicate": "Duplicidade", "suggested": "Sugerida (IA)", "approved": "Aprovada",
    "rejected": "Rejeitada", "manual": "Manual",
    "open": "Em aberto", "partial": "Parcial", "paid": "Paga", "cancelled": "Cancelada",
    "resolved": "Resolvida", "dismissed": "Descartada", "available": "Disponível",
    "used": "Utilizado", "issued": "Emitida", "partially_paid": "Parcialmente paga",
    "inbound": "Entrada", "outbound": "Saída", "unrelated": "Sem relação", "active": "Ativa",
    "debit": "Débito", "credit": "Crédito", "payment": "Pagamento",
    "acquirer_collection": "Recolhimento adquirente", "guide": "Guia",
    "high": "Alta", "medium": "Média", "low": "Baixa",
}


def label(value) -> str:
    value = getattr(value, "value", value)
    return STATUS_LABELS.get(str(value), str(value)) if value is not None else ""


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT)


@dataclass
class Table:
    title: str
    columns: list[str]
    rows: list[list]
    money_columns: list[int] = field(default_factory=list)


@dataclass
class Report:
    key: str
    title: str
    company_name: str
    company_cnpj: str
    period_start: date
    period_end: date
    summary: list[tuple[str, object]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "report": self.key, "title": self.title,
            "company": {"name": self.company_name, "cnpj": self.company_cnpj},
            "period_start": self.period_start.isoformat(), "period_end": self.period_end.isoformat(),
            "summary": [{"label": k, "value": _json(v)} for k, v in self.summary],
            "tables": [
                {"title": t.title, "columns": t.columns, "rows": [[_json(c) for c in row] for row in t.rows]}
                for t in self.tables
            ],
            "notes": self.notes,
        }


def _json(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _transactions(db, company_id, start, end, source=DocumentSource.bank):
    return (
        select(Transaction)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == company_id, Document.source == source,
            Transaction.transaction_date >= start, Transaction.transaction_date <= end,
        )
    )


def _new(key, title, company, start, end) -> Report:
    return Report(key=key, title=title, company_name=company.legal_name, company_cnpj=company.cnpj or "",
                  period_start=start, period_end=end)


def _bank_reconciliation_metrics(db, company_id, start, end):
    """Classifica cada lançamento do extrato uma única vez, pela sua data."""
    bank = _transactions(db, company_id, start, end).subquery()
    confirmed = bank.c.id.in_(transaction_ids_by_status(company_id, CONFIRMED_STATUSES))
    divergent = bank.c.id.in_(transaction_ids_by_status(company_id, (MatchStatus.divergent,)))
    total, reconciled, divergent_transactions = db.execute(
        select(
            func.count(),
            func.count().filter(confirmed),
            func.count().filter(~confirmed, divergent),
        ).select_from(bank)
    ).one()
    pending = total - reconciled
    rate = (Decimal(reconciled) / total * 100).quantize(CENT) if total else None
    # O arredondamento nunca deve declarar 100% enquanto houver pendências.
    if pending and rate == 100:
        rate = Decimal("99.99")
    return {
        "bank_transactions": total,
        "reconciled": reconciled,
        "pending": pending,
        "divergent_transactions": divergent_transactions,
        "reconciliation_rate": str(rate) if rate is not None else None,
    }


# ------------------------------------------------------------------ painel

def dashboard(db: Session, company, start: date, end: date, *, include_fiscal=True, include_tax=True) -> dict:
    company_id = company.id
    metrics = _bank_reconciliation_metrics(db, company_id, start, end)

    # Fila operacional da empresa (pares/agrupamentos, de todos os períodos).
    # Não faz parte do denominador da taxa de conciliação do extrato.
    pending_review, divergent = db.execute(
        select(
            func.count(ReconciliationMatch.id),
            func.count(ReconciliationMatch.id).filter(ReconciliationMatch.status == MatchStatus.divergent),
        )
        .join(Reconciliation, Reconciliation.id == ReconciliationMatch.reconciliation_id)
        .where(Reconciliation.company_id == company_id, Reconciliation.status == ReconciliationStatus.completed,
               ReconciliationMatch.status.in_(REVIEW_STATUSES))
    ).one()

    documents = dict(db.execute(
        select(Document.status, func.count(Document.id))
        .where(Document.company_id == company_id,
               func.date(Document.created_at) >= start, func.date(Document.created_at) <= end)
        .group_by(Document.status)
    ).all())

    findings = db.execute(
        select(FiscalFinding.finding_type, FiscalFinding.severity, func.count(FiscalFinding.id))
        .where(FiscalFinding.company_id == company_id, FiscalFinding.status == "open")
        .group_by(FiscalFinding.finding_type, FiscalFinding.severity)
    ).all() if include_fiscal else []
    by_type: dict = {}
    by_severity = {"high": 0, "medium": 0, "low": 0}
    for finding_type, severity, count in findings:
        by_type[finding_type] = by_type.get(finding_type, 0) + count
        by_severity[severity] = by_severity.get(severity, 0) + count

    cbs_open = db.scalar(
        select(func.coalesce(func.sum(TaxRecord.amount), 0)).where(
            TaxRecord.company_id == company_id, TaxRecord.tax == "cbs", TaxRecord.record_type == "debit",
            TaxRecord.status.in_(("open", "partially_paid")),
        )
    ) if include_tax else ZERO

    # Fluxo dos ultimos 6 meses ate o fim do periodo
    months = []
    first = date(end.year, end.month, 1)
    for offset in range(5, -1, -1):
        index = first.year * 12 + first.month - 1 - offset
        month_start = date(index // 12, index % 12 + 1, 1)
        nxt = date((index + 1) // 12, (index + 1) % 12 + 1, 1)
        inflow, outflow = db.execute(
            select(
                func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount > 0), 0),
                func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount < 0), 0),
            ).join(Document, Document.id == Transaction.document_id).where(
                Document.company_id == company_id, Document.source == DocumentSource.bank,
                Transaction.transaction_date >= month_start, Transaction.transaction_date < nxt,
            )
        ).one()
        months.append({"month": month_start.strftime("%Y-%m"), "inflow": str(money(inflow)),
                       "outflow": str(money(abs(Decimal(outflow)))), "net": str(money(Decimal(inflow) + Decimal(outflow)))})

    integrations = dict(db.execute(
        select(Integration.status, func.count(Integration.id))
        .where(Integration.company_id == company_id).group_by(Integration.status)
    ).all())

    fin = financial.summary(db, company_id)

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "reconciliation": {
            **metrics,
            "pending_review": pending_review,
            "divergent": divergent,
        },
        "documents": {getattr(k, "value", k): v for k, v in documents.items()},
        "fiscal_findings": {"open_by_type": by_type, "open_by_severity": by_severity,
                            "open_total": sum(by_type.values())},
        "tax": {"cbs_open_debits": str(money(cbs_open))},
        "financial": {"payable": fin["payable"], "receivable": fin["receivable"], "alerts": fin["alerts"]},
        "cash_flow": months,
        "integrations": integrations,
    }


# ------------------------------------------------------------------ relatorios

def reconciliation_report(db, company, start, end) -> Report:
    report = _new("reconciliation", "Relatório de conciliação bancária", company, start, end)
    confirmed = transaction_ids_by_status(company.id, CONFIRMED_STATUSES)
    metrics = _bank_reconciliation_metrics(db, company.id, start, end)
    rows = db.execute(
        select(ReconciliationMatch.status, func.count(ReconciliationMatch.id))
        .join(Reconciliation, Reconciliation.id == ReconciliationMatch.reconciliation_id)
        .where(Reconciliation.company_id == company.id, Reconciliation.status == ReconciliationStatus.completed,
               func.date(Reconciliation.started_at) >= start, func.date(Reconciliation.started_at) <= end)
        .group_by(ReconciliationMatch.status)
    ).all()
    pending = db.scalars(
        _transactions(db, company.id, start, end).where(Transaction.id.not_in(confirmed))
        .order_by(Transaction.transaction_date)
    ).all()
    report.summary = [
        ("Transações do extrato", metrics["bank_transactions"]),
        ("Conciliadas", metrics["reconciled"]),
        ("Pendentes", metrics["pending"]),
        ("Transações com divergência", metrics["divergent_transactions"]),
        ("Taxa de conciliação (%)", Decimal(metrics["reconciliation_rate"]) if metrics["reconciliation_rate"] is not None else None),
    ]
    report.tables.append(Table("Resultados de execuções iniciadas no período (por item)", ["Situação", "Quantidade"],
                               [[label(s), c] for s, c in sorted(rows, key=lambda r: r[0].value)]))
    report.tables.append(Table(
        "Transações do extrato pendentes de conciliação", ["Data", "Descrição", "Valor"],
        [[t.transaction_date, t.description, money(t.amount)] for t in pending], money_columns=[2],
    ))
    return report


def divergences_report(db, company, start, end, *, include_fiscal=True) -> Report:
    report = _new("divergences", "Relatório de divergências", company, start, end)
    matches = db.scalars(
        select(ReconciliationMatch)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatch.reconciliation_id)
        .where(Reconciliation.company_id == company.id, Reconciliation.status == ReconciliationStatus.completed,
               ReconciliationMatch.status.in_((MatchStatus.divergent, MatchStatus.duplicate) + REVIEW_STATUSES),
               func.date(Reconciliation.started_at) >= start, func.date(Reconciliation.started_at) <= end)
        .order_by(ReconciliationMatch.created_at)
    ).all()
    findings = db.scalars(
        select(FiscalFinding).where(
            FiscalFinding.company_id == company.id,
            FiscalFinding.reference_date >= start, FiscalFinding.reference_date <= end,
        ).order_by(FiscalFinding.reference_date)
    ).all() if include_fiscal else []
    report.summary = [
        ("Itens de conciliação para revisão", len(matches)),
        ("Pendências fiscais", len(findings)),
        ("Pendências fiscais em aberto", sum(1 for f in findings if f.status == "open")),
    ]
    report.tables.append(Table(
        "Conciliação bancária", ["Situação", "Confiança", "Explicação"],
        [[label(m.status), m.confidence, m.explanation or ""] for m in matches],
    ))
    report.tables.append(Table(
        "Conciliação fiscal", ["Data", "Gravidade", "Situação", "Pendência", "Valor", "Diferença"],
        [[f.reference_date, label(f.severity), label(f.status), f.title, money(f.amount) if f.amount is not None else None,
          money(f.difference) if f.difference is not None else None] for f in findings],
        money_columns=[4, 5],
    ))
    return report


def _entries_report(db, company, start, end, kind) -> Report:
    payable = kind == "payable"
    report = _new("payments" if payable else "receipts",
                  "Relatório de pagamentos" if payable else "Relatório de recebimentos", company, start, end)
    entries = db.scalars(
        select(FinancialEntry).where(
            FinancialEntry.company_id == company.id, FinancialEntry.kind == kind,
            FinancialEntry.due_date >= start, FinancialEntry.due_date <= end,
            FinancialEntry.status != "cancelled",
        ).order_by(FinancialEntry.due_date)
    ).all()
    reference = financial.today()
    total = sum((money(e.amount) for e in entries), ZERO)
    settled = sum((money(e.paid_amount) for e in entries), ZERO)
    overdue = [e for e in entries if financial.is_overdue(e, reference)]
    report.summary = [
        ("Lançamentos", len(entries)),
        ("Valor total", total),
        ("Pago" if payable else "Recebido", settled),
        ("Em aberto", total - settled),
        ("Vencidos", len(overdue)),
        ("Valor vencido", sum((financial.open_balance(e) for e in overdue), ZERO)),
    ]
    report.tables.append(Table(
        "Lançamentos do período",
        ["Vencimento", "Descrição", "Situação", "Valor", "Pago" if payable else "Recebido", "Em aberto"],
        [[e.due_date, e.description,
          "Vencida" if financial.is_overdue(e, reference) else label(e.status),
          money(e.amount), money(e.paid_amount), financial.open_balance(e)] for e in entries],
        money_columns=[3, 4, 5],
    ))
    settlements = db.execute(
        select(FinancialSettlement, FinancialEntry.description)
        .join(FinancialEntry, FinancialEntry.id == FinancialSettlement.entry_id)
        .where(FinancialEntry.company_id == company.id, FinancialEntry.kind == kind,
               FinancialSettlement.status == "confirmed",
               FinancialSettlement.settled_at >= start, FinancialSettlement.settled_at <= end)
        .order_by(FinancialSettlement.settled_at)
    ).all()
    report.tables.append(Table(
        "Baixas confirmadas", ["Data", "Conta", "Valor"],
        [[s.settled_at, description, money(s.amount)] for s, description in settlements], money_columns=[2],
    ))
    return report


def payments_report(db, company, start, end) -> Report:
    return _entries_report(db, company, start, end, "payable")


def receipts_report(db, company, start, end) -> Report:
    return _entries_report(db, company, start, end, "receivable")


def fiscal_documents_report(db, company, start, end) -> Report:
    report = _new("fiscal_documents", "Relatório de documentos fiscais", company, start, end)
    docs = db.scalars(
        select(FiscalDocument).where(
            FiscalDocument.company_id == company.id,
            FiscalDocument.issue_date >= start, FiscalDocument.issue_date <= end,
        ).order_by(FiscalDocument.issue_date)
    ).all()
    active = [d for d in docs if d.status == "active"]

    def total(direction, tax=None):
        items = [d for d in active if d.direction == direction]
        if tax:
            return sum((Decimal(str((d.taxes or {}).get(tax) or 0)) for d in items), ZERO).quantize(CENT)
        return sum((money(d.total_amount) for d in items), ZERO)

    report.summary = [
        ("Notas no período", len(docs)),
        ("Canceladas", len(docs) - len(active)),
        ("Entradas (compras)", total("inbound")),
        ("Saídas (vendas)", total("outbound")),
        ("CBS destacada nas saídas", total("outbound", "cbs")),
        ("IBS destacado nas saídas", total("outbound", "ibs")),
    ]
    report.tables.append(Table(
        "Notas fiscais", ["Emissão", "Modelo", "Número", "Tipo", "Emitente", "Destinatário", "Situação", "Valor", "CBS"],
        [[d.issue_date, d.model.upper(), d.number or "", label(d.direction), d.issuer_name or d.issuer_document or "",
          d.recipient_name or d.recipient_document or "", label(d.status), money(d.total_amount),
          money((d.taxes or {}).get("cbs")) if (d.taxes or {}).get("cbs") is not None else None] for d in docs],
        money_columns=[7, 8],
    ))
    return report


def tax_report(db, company, start, end) -> Report:
    from app.services.tax import DISCLAIMER, cbs_summary

    report = _new("tax", "Relatório tributário (CBS)", company, start, end)
    periods = cbs_summary(db, company.id, start, end)
    records = db.scalars(
        select(TaxRecord).where(
            TaxRecord.company_id == company.id, TaxRecord.tax == "cbs",
            TaxRecord.period >= start.replace(day=1), TaxRecord.period <= end,
        ).order_by(TaxRecord.period, TaxRecord.record_type, TaxRecord.external_id)
    ).all()
    report.summary = [
        ("Débitos", sum((Decimal(p["debits"]) for p in periods), ZERO)),
        ("Débitos em aberto", sum((Decimal(p["open_debits"]) for p in periods), ZERO)),
        ("Créditos", sum((Decimal(p["credits"]) for p in periods), ZERO)),
        ("Pagamentos", sum((Decimal(p["payments"]) for p in periods), ZERO)),
        ("Recolhimentos pelo adquirente", sum((Decimal(p["acquirer_collections"]) for p in periods), ZERO)),
    ]
    report.tables.append(Table(
        "Resumo por competência",
        ["Competência", "Débitos", "Em aberto", "Créditos", "Pagamentos", "Adquirente", "Saldo estimado"],
        [[p["period"], Decimal(p["debits"]), Decimal(p["open_debits"]), Decimal(p["credits"]),
          Decimal(p["payments"]), Decimal(p["acquirer_collections"]), Decimal(p["estimated_balance"])] for p in periods],
        money_columns=[1, 2, 3, 4, 5, 6],
    ))
    report.tables.append(Table(
        "Registros", ["Competência", "Tipo", "Identificador", "Situação", "Vencimento", "Valor"],
        [[r.period.strftime("%Y-%m"), label(r.record_type), r.external_id, label(r.status), r.due_date,
          money(r.amount)] for r in records],
        money_columns=[5],
    ))
    report.notes.append(DISCLAIMER)
    return report


def monthly_report(db, company, start, end, *, include_fiscal=True, include_tax=True) -> Report:
    report = _new("monthly", "Relatório mensal da empresa", company, start, end)
    data = dashboard(db, company, start, end, include_fiscal=include_fiscal, include_tax=include_tax)
    rec = data["reconciliation"]
    fin = data["financial"]
    inflow, outflow = db.execute(
        select(
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount > 0), 0),
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount < 0), 0),
        ).join(Document, Document.id == Transaction.document_id).where(
            Document.company_id == company.id, Document.source == DocumentSource.bank,
            Transaction.transaction_date >= start, Transaction.transaction_date <= end,
        )
    ).one()
    report.summary = [
        ("Entradas no extrato", money(inflow)),
        ("Saídas no extrato", money(abs(Decimal(outflow)))),
        ("Saldo do período", money(Decimal(inflow) + Decimal(outflow))),
        ("Transações conciliadas", f"{rec['reconciled']} de {rec['bank_transactions']}"),
        ("Pendentes do extrato no período", rec["pending"]),
        ("Divergências do extrato no período", rec["divergent_transactions"]),
        ("Itens para revisão (todos os períodos)", rec["pending_review"]),
        ("Pendências fiscais abertas", data["fiscal_findings"]["open_total"]),
        ("A pagar em aberto", Decimal(fin["payable"]["open_amount"])),
        ("A receber em aberto", Decimal(fin["receivable"]["open_amount"])),
        ("Débitos de CBS em aberto", Decimal(data["tax"]["cbs_open_debits"])),
    ]
    report.tables.append(Table(
        "Fluxo de caixa (últimos 6 meses)", ["Mês", "Entradas", "Saídas", "Saldo"],
        [[m["month"], Decimal(m["inflow"]), Decimal(m["outflow"]), Decimal(m["net"])] for m in data["cash_flow"]],
        money_columns=[1, 2, 3],
    ))
    report.tables.append(Table(
        "Pendências fiscais abertas por tipo", ["Tipo", "Quantidade"],
        [[t, c] for t, c in sorted(data["fiscal_findings"]["open_by_type"].items())],
    ))
    report.notes += [str(a) for a in fin["alerts"]]
    return report


REPORTS = {
    "reconciliation": reconciliation_report,
    "divergences": divergences_report,
    "payments": payments_report,
    "receipts": receipts_report,
    "fiscal_documents": fiscal_documents_report,
    "tax": tax_report,
    "monthly": monthly_report,
}
