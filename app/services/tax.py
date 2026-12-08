"""Resumo dos registros tributarios (CBS) consultados na Receita Federal."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import TaxRecord


DISCLAIMER = (
    "Valores consultados na Apuração Assistida da CBS para acompanhamento. "
    "Não substituem a apuração oficial nem alteram registros da Receita Federal."
)


def _money(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


def cbs_summary(db: Session, company_id, period_from: date | None = None, period_to: date | None = None) -> list[dict]:
    query = select(TaxRecord).where(
        TaxRecord.company_id == company_id, TaxRecord.tax == "cbs",
        TaxRecord.status != "cancelled",
    )
    if period_from:
        query = query.where(TaxRecord.period >= period_from.replace(day=1))
    if period_to:
        query = query.where(TaxRecord.period <= period_to)

    totals = defaultdict(lambda: defaultdict(Decimal))
    for record in db.scalars(query):
        row = totals[record.period]
        amount = Decimal(record.amount)
        if record.record_type == "debit":
            row["debits"] += amount
            if record.status in ("open", "partially_paid"):
                row["open_debits"] += amount
        elif record.record_type == "credit":
            row["credits"] += amount
            row["credits_available"] += amount - Decimal(record.used_amount or 0)
        elif record.record_type == "payment":
            row["payments"] += amount
        elif record.record_type == "acquirer_collection":
            row["acquirer_collections"] += amount

    result = []
    for period in sorted(totals, reverse=True):
        row = totals[period]
        estimated = row["debits"] - row["credits"] - row["acquirer_collections"] - row["payments"]
        result.append({
            "period": period.strftime("%Y-%m"),
            "debits": _money(row["debits"]),
            "open_debits": _money(row["open_debits"]),
            "credits": _money(row["credits"]),
            "credits_available": _money(row["credits_available"]),
            "payments": _money(row["payments"]),
            "acquirer_collections": _money(row["acquirer_collections"]),
            "estimated_balance": _money(estimated),
        })
    return result
