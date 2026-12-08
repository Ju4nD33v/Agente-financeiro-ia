"""
Conciliacao fiscal e tributaria (Modulo 4).

Cruza notas fiscais, extrato bancario, contas a pagar/receber e registros
da CBS e gera pendencias (FiscalFinding) para conferencia do contador:

- invoice_without_payment: nota vencida sem pagamento/recebimento no banco;
- amount_mismatch: pagamento ao mesmo CNPJ com valor diferente da nota;
- payment_without_invoice: pagamento a um CNPJ sem nota fiscal correspondente;
- receipt_without_invoice: recebimento de um CNPJ sem nota emitida;
- cbs_debit_overdue: debito de CBS vencido e em aberto;
- cbs_payment_not_in_bank: pagamento de CBS informado pela Receita sem saida no banco;
- cbs_document_divergence: CBS destacada nas notas de saida diferente do debito apurado.

As pendencias sao apontamentos para revisao: nada e alterado nos
documentos, no extrato ou nos registros da Receita Federal.
"""

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, true
from sqlalchemy.orm import Session

from app.models import (
    Document,
    DocumentSource,
    FinancialEntry,
    FinancialSettlement,
    FiscalDocument,
    FiscalFinding,
    FiscalReconciliationRun,
    TaxRecord,
    Transaction,
)
from app.services.financial import service as financial


PAYMENT_GRACE_DAYS = 30          # nota sem parcelas: prazo padrao para pagar
MATCH_WINDOW_BEFORE = 10         # pagamento antecipado
MATCH_WINDOW_AFTER = 90
CBS_PAYMENT_WINDOW = 3
DIVERGENCE_TOLERANCE = Decimal("0.01")
CBS_TOLERANCE = Decimal("1.00")
FINDING_TYPES = (
    "invoice_without_payment", "amount_mismatch", "payment_without_invoice",
    "receipt_without_invoice", "cbs_debit_overdue", "cbs_payment_not_in_bank",
    "cbs_document_divergence",
)
CENT = Decimal("0.01")


@dataclass
class Detected:
    finding_type: str
    severity: str
    title: str
    explanation: str
    key: tuple
    amount: Decimal | None = None
    difference: Decimal | None = None
    reference_date: date | None = None
    transaction_id: object = None
    fiscal_document_id: object = None
    tax_record_id: object = None
    financial_entry_id: object = None
    evidence: dict = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        raw = "|".join([self.finding_type, *map(str, self.key)])
        return hashlib.sha256(raw.encode()).hexdigest()


def money(value) -> str:
    return str(Decimal(value).quantize(CENT))


def br(value) -> str:
    text = f"{Decimal(value).quantize(CENT):,.2f}"
    return "R$ " + text.replace(",", "X").replace(".", ",").replace("X", ".")


def _due_date(doc: FiscalDocument) -> date | None:
    dates = []
    for item in doc.installments or []:
        try:
            dates.append(date.fromisoformat(str(item.get("due_date"))[:10]))
        except (TypeError, ValueError, AttributeError):
            continue
    if dates:
        return max(dates)
    return doc.issue_date + timedelta(days=PAYMENT_GRACE_DAYS) if doc.issue_date else None


def _expected_amounts(doc: FiscalDocument) -> set[Decimal]:
    amounts = {Decimal(doc.total_amount).quantize(CENT)}
    for item in doc.installments or []:
        try:
            amounts.add(Decimal(str(item.get("amount"))).quantize(CENT))
        except (ArithmeticError, TypeError, ValueError, AttributeError):
            continue
    return amounts


def _party(doc: FiscalDocument) -> str | None:
    return doc.issuer_document if doc.direction == "inbound" else doc.recipient_document


def _bank_transactions(db: Session, company_id, start: date, end: date) -> list[Transaction]:
    return list(db.scalars(
        select(Transaction)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == company_id,
            Document.source == DocumentSource.bank,
            Transaction.transaction_date >= start,
            Transaction.transaction_date <= end,
        )
        .order_by(Transaction.transaction_date, Transaction.id)
    ))


def _settled_documents(db: Session, company_id) -> dict:
    """Notas com conta a pagar/receber baixada: fiscal_document_id -> transacoes da baixa."""
    rows = db.execute(
        select(FinancialEntry.fiscal_document_id, FinancialEntry.status, FinancialSettlement.transaction_id)
        .outerjoin(
            FinancialSettlement,
            (FinancialSettlement.entry_id == FinancialEntry.id) & (FinancialSettlement.status == "confirmed"),
        )
        .where(FinancialEntry.company_id == company_id, FinancialEntry.fiscal_document_id.is_not(None))
    ).all()
    result: dict = {}
    for fiscal_id, status, transaction_id in rows:
        if status == "paid" or transaction_id is not None:
            result.setdefault(fiscal_id, set())
            if transaction_id:
                result[fiscal_id].add(transaction_id)
    return result


def detect(db: Session, company, start: date, end: date, today: date | None = None) -> list[Detected]:
    today = today or financial.today()
    company_id = company.id
    found: list[Detected] = []

    documents = list(db.scalars(
        select(FiscalDocument).where(
            FiscalDocument.company_id == company_id,
            FiscalDocument.status == "active",
            FiscalDocument.direction.in_(("inbound", "outbound")),
            FiscalDocument.issue_date >= start,
            FiscalDocument.issue_date <= end,
        ).order_by(FiscalDocument.issue_date, FiscalDocument.id)
    ))

    transactions = _bank_transactions(
        db, company_id, start - timedelta(days=MATCH_WINDOW_BEFORE), end + timedelta(days=MATCH_WINDOW_AFTER)
    )
    settled = _settled_documents(db, company_id)
    used: set = set()
    for ids in settled.values():
        used |= ids

    # ---- notas x banco
    for doc in documents:
        if doc.id in settled:
            continue
        sign = -1 if doc.direction == "inbound" else 1
        party = _party(doc)
        window_end = (_due_date(doc) or doc.issue_date) + timedelta(days=MATCH_WINDOW_AFTER)
        candidates = [
            t for t in transactions
            if t.id not in used
            and (Decimal(t.amount) > 0) == (sign > 0)
            and doc.issue_date - timedelta(days=MATCH_WINDOW_BEFORE) <= t.transaction_date <= window_end
        ]
        amounts = _expected_amounts(doc)
        exact = [t for t in candidates if abs(Decimal(t.amount)).quantize(CENT) in amounts]
        same_party_exact = [t for t in exact if party and t.counterparty_document == party]
        match = (same_party_exact or exact or [None])[0]
        if match is not None:
            used.add(match.id)
            continue

        same_party = [t for t in candidates if party and t.counterparty_document == party]
        label = "Compra" if doc.direction == "inbound" else "Venda"
        number = f"{doc.model.upper()} {doc.number or doc.access_key or ''}".strip()
        if same_party:
            tx = min(same_party, key=lambda t: abs(abs(Decimal(t.amount)) - Decimal(doc.total_amount)))
            used.add(tx.id)
            difference = (abs(Decimal(tx.amount)) - Decimal(doc.total_amount)).quantize(CENT)
            ratio = abs(difference) / Decimal(doc.total_amount) if doc.total_amount else Decimal(1)
            found.append(Detected(
                finding_type="amount_mismatch",
                severity="high" if ratio > Decimal("0.05") else "medium",
                title=f"Valor diferente da nota: {number}",
                explanation=(
                    f"{label} de {br(doc.total_amount)} ({number}) e movimentação de "
                    f"{br(abs(Decimal(tx.amount)))} em {tx.transaction_date:%d/%m/%Y} com o mesmo CNPJ. "
                    f"Diferença de {br(difference)}: verifique descontos, juros, retenções ou pagamento parcial."
                ),
                key=(doc.id, tx.id), amount=Decimal(doc.total_amount), difference=difference,
                reference_date=doc.issue_date, transaction_id=tx.id, fiscal_document_id=doc.id,
                evidence={"nota": money(doc.total_amount), "banco": money(abs(Decimal(tx.amount))),
                          "cnpj": party, "data_banco": tx.transaction_date.isoformat()},
            ))
            continue

        due = _due_date(doc)
        if due is None or due >= today:
            continue  # ainda no prazo
        days_late = (today - due).days
        found.append(Detected(
            finding_type="invoice_without_payment",
            severity="high" if days_late > 60 else "medium",
            title=f"{label} sem {'pagamento' if sign < 0 else 'recebimento'}: {number}",
            explanation=(
                f"{number} de {br(doc.total_amount)} emitida em {doc.issue_date:%d/%m/%Y} "
                f"({doc.issuer_name if sign < 0 else doc.recipient_name or 'contraparte'}) "
                f"não tem {'pagamento' if sign < 0 else 'recebimento'} correspondente no extrato "
                f"{days_late} dia(s) após o vencimento ({due:%d/%m/%Y})."
            ),
            key=(doc.id,), amount=Decimal(doc.total_amount), reference_date=doc.issue_date,
            fiscal_document_id=doc.id,
            evidence={"vencimento": due.isoformat(), "dias_em_atraso": days_late, "cnpj": party},
        ))

    # ---- banco x notas (so movimentos identificados com CNPJ de terceiros)
    for tx in transactions:
        if tx.id in used or not (start <= tx.transaction_date <= end):
            continue
        party = tx.counterparty_document
        if not party or len(party) != 14 or party == company.cnpj or party[:8] == (company.cnpj or "")[:8]:
            continue
        amount = Decimal(tx.amount)
        outgoing = amount < 0
        found.append(Detected(
            finding_type="payment_without_invoice" if outgoing else "receipt_without_invoice",
            severity="medium" if outgoing else "low",
            title=("Pagamento sem nota fiscal" if outgoing else "Recebimento sem nota emitida")
            + f": {tx.counterparty_name or party}",
            explanation=(
                f"{'Pagamento' if outgoing else 'Recebimento'} de {br(abs(amount))} em "
                f"{tx.transaction_date:%d/%m/%Y} ({tx.description}) para o CNPJ {party} "
                f"sem nota fiscal {'de entrada' if outgoing else 'de saída'} correspondente no sistema."
            ),
            key=(tx.id,), amount=abs(amount), reference_date=tx.transaction_date, transaction_id=tx.id,
            evidence={"cnpj": party, "descricao": tx.description},
        ))

    # ---- CBS
    tax_records = list(db.scalars(
        select(TaxRecord).where(
            TaxRecord.company_id == company_id, TaxRecord.tax == "cbs",
            TaxRecord.period >= start.replace(day=1), TaxRecord.period <= end,
        )
    ))

    for record in tax_records:
        if record.record_type == "debit" and record.status in ("open", "partially_paid") \
                and record.due_date and record.due_date < today:
            days_late = (today - record.due_date).days
            found.append(Detected(
                finding_type="cbs_debit_overdue", severity="high",
                title=f"Débito de CBS vencido ({record.period:%m/%Y})",
                explanation=(
                    f"Débito {record.external_id} de {br(record.amount)} venceu em "
                    f"{record.due_date:%d/%m/%Y} e consta em aberto na Receita Federal "
                    f"({days_late} dia(s)). Confira e, se for o caso, gere a guia."
                ),
                key=(record.id,), amount=Decimal(record.amount), reference_date=record.period,
                tax_record_id=record.id,
                evidence={"vencimento": record.due_date.isoformat(), "dias_em_atraso": days_late},
            ))

    cbs_window = _bank_transactions(
        db, company_id, start - timedelta(days=CBS_PAYMENT_WINDOW), end + timedelta(days=60)
    )
    for record in tax_records:
        if record.record_type != "payment" or not record.payment_date:
            continue
        target = Decimal(record.amount).quantize(CENT)
        match = next((
            t for t in cbs_window
            if t.id not in used and Decimal(t.amount) < 0
            and abs(Decimal(t.amount)).quantize(CENT) == target
            and abs((t.transaction_date - record.payment_date).days) <= CBS_PAYMENT_WINDOW
        ), None)
        if match is not None:
            used.add(match.id)
            continue
        found.append(Detected(
            finding_type="cbs_payment_not_in_bank", severity="medium",
            title=f"Pagamento de CBS sem saída no banco ({record.period:%m/%Y})",
            explanation=(
                f"A Receita Federal informa pagamento de {br(record.amount)} em "
                f"{record.payment_date:%d/%m/%Y} ({record.external_id}), mas não há débito "
                f"desse valor no extrato até {CBS_PAYMENT_WINDOW} dia(s) da data. "
                "Verifique se o extrato da conta pagadora foi importado."
            ),
            key=(record.id,), amount=Decimal(record.amount), reference_date=record.payment_date,
            tax_record_id=record.id,
        ))

    # CBS destacada nas notas de saida x debito apurado, por competencia
    by_period: dict = {}
    for doc in documents:
        if doc.direction != "outbound":
            continue
        cbs = (doc.taxes or {}).get("cbs")
        if cbs is None:
            continue
        period = doc.issue_date.replace(day=1)
        by_period[period] = by_period.get(period, Decimal(0)) + Decimal(str(cbs))
    debits: dict = {}
    for record in tax_records:
        if record.record_type == "debit" and record.status != "cancelled":
            debits[record.period] = debits.get(record.period, Decimal(0)) + Decimal(record.amount)
    for period, from_documents in by_period.items():
        if period not in debits:
            continue  # sem dados da Receita para comparar
        difference = (debits[period] - from_documents).quantize(CENT)
        if abs(difference) <= CBS_TOLERANCE:
            continue
        found.append(Detected(
            finding_type="cbs_document_divergence", severity="medium",
            title=f"CBS das notas diferente do débito apurado ({period:%m/%Y})",
            explanation=(
                f"As notas de saída de {period:%m/%Y} destacam {br(from_documents)} de CBS e a "
                f"apuração assistida mostra {br(debits[period])} de débito (diferença de {br(difference)}). "
                "Podem faltar notas no sistema ou haver ajustes na apuração."
            ),
            key=(period.isoformat(),), amount=from_documents, difference=difference, reference_date=period,
            evidence={"cbs_notas": money(from_documents), "cbs_debitos": money(debits[period])},
        ))

    return found


def run(db: Session, company, start: date, end: date, user_id=None) -> FiscalReconciliationRun:
    """Executa a conciliacao fiscal e atualiza as pendencias (sem commit)."""

    now = datetime.now(timezone.utc)
    run_record = FiscalReconciliationRun(
        company_id=company.id, created_by=user_id, period_start=start, period_end=end,
        status="completed", started_at=now,
    )
    db.add(run_record)
    db.flush()

    detected = detect(db, company, start, end)
    fingerprints = {d.fingerprint for d in detected}
    existing = {
        f.fingerprint: f for f in db.scalars(
            select(FiscalFinding).where(
                FiscalFinding.company_id == company.id,
                FiscalFinding.fingerprint.in_(fingerprints),
            )
        )
    } if fingerprints else {}

    created = updated = 0
    for item in detected:
        finding = existing.get(item.fingerprint)
        values = dict(
            finding_type=item.finding_type, severity=item.severity, title=item.title[:200],
            explanation=item.explanation[:1000], amount=item.amount, difference=item.difference,
            reference_date=item.reference_date, transaction_id=item.transaction_id,
            fiscal_document_id=item.fiscal_document_id, tax_record_id=item.tax_record_id,
            financial_entry_id=item.financial_entry_id, evidence=item.evidence,
        )
        if finding is None:
            db.add(FiscalFinding(company_id=company.id, run_id=run_record.id, fingerprint=item.fingerprint,
                                 status="open", **values))
            created += 1
        elif finding.status == "open":
            for key, value in values.items():
                setattr(finding, key, value)
            finding.run_id = run_record.id
            updated += 1
        # resolvidas/descartadas pelo usuario continuam como estao

    # Pendencias abertas do periodo que deixaram de existir: resolvidas automaticamente.
    stale = db.scalars(
        select(FiscalFinding).where(
            FiscalFinding.company_id == company.id,
            FiscalFinding.status == "open",
            FiscalFinding.reference_date >= start.replace(day=1),
            FiscalFinding.reference_date <= end,
            FiscalFinding.fingerprint.not_in(fingerprints) if fingerprints else true(),
        )
    ).all()
    for finding in stale:
        finding.status = "resolved"
        finding.resolved_at = now
        finding.resolution_note = "Resolvida automaticamente: não foi mais encontrada na conciliação."

    counts: dict = {}
    for item in detected:
        counts[item.finding_type] = counts.get(item.finding_type, 0) + 1
    run_record.summary = {
        "detected": len(detected), "created": created, "updated": updated,
        "auto_resolved": len(stale), "by_type": counts,
    }
    run_record.finished_at = datetime.now(timezone.utc)
    db.flush()
    return run_record
