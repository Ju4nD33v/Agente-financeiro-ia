"""Registros tributarios da CBS e guias (Modulo 3). Somente leitura dos dados oficiais."""

import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db
from app.models import Integration, TaxRecord
from app.permissions import CompanyAccess, company_member, company_viewer
from app.schemas import GuideIn, TaxRecordOut
from app.services.integrations import registry
from app.services.integrations.base import IntegrationError


router = APIRouter(prefix="/tax", tags=["Tributos (CBS)"])

DISCLAIMER = (
    "Valores consultados na Apuração Assistida da CBS para acompanhamento. "
    "Não substituem a apuração oficial nem alteram registros da Receita Federal."
)


def _money(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


@router.get("/records", response_model=list[TaxRecordOut])
def list_records(
    record_type: str | None = Query(None, pattern="^(debit|credit|payment|acquirer_collection|guide)$"),
    status: str | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    tax: str = "cbs",
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    query = select(TaxRecord).where(TaxRecord.company_id == access.company_id, TaxRecord.tax == tax)
    if record_type:
        query = query.where(TaxRecord.record_type == record_type)
    if status:
        query = query.where(TaxRecord.status == status)
    if period_from:
        query = query.where(TaxRecord.period >= period_from.replace(day=1))
    if period_to:
        query = query.where(TaxRecord.period <= period_to)
    return db.scalars(
        query.order_by(TaxRecord.period.desc(), TaxRecord.record_type, TaxRecord.external_id)
        .limit(limit).offset(offset)
    ).all()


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


@router.get("/cbs/summary")
def summary(
    period_from: date | None = None,
    period_to: date | None = None,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    return {"disclaimer": DISCLAIMER, "periods": cbs_summary(db, access.company_id, period_from, period_to)}


@router.post("/guides", status_code=201)
def generate_guide(
    payload: GuideIn,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    debits = db.scalars(
        select(TaxRecord).where(
            TaxRecord.company_id == access.company_id,
            TaxRecord.id.in_(payload.debit_ids),
            TaxRecord.record_type == "debit",
        )
    ).all()
    if len(debits) != len(set(payload.debit_ids)):
        raise HTTPException(status_code=404, detail="Débito não encontrado.")
    if any(d.status not in ("open", "partially_paid") for d in debits):
        raise HTTPException(status_code=409, detail="Só é possível gerar guia para débitos em aberto.")

    integration_ids = {d.integration_id for d in debits}
    if len(integration_ids) != 1 or None in integration_ids:
        raise HTTPException(status_code=422, detail="Os débitos devem vir de uma mesma integração com a Receita.")
    integration = db.scalar(select(Integration).where(
        Integration.id == integration_ids.pop(), Integration.company_id == access.company_id,
    ))
    if integration is None or integration.status == "inactive":
        raise HTTPException(status_code=409, detail="Integração com a Receita Federal inativa.")

    try:
        connector = registry.build_connector(db, integration, access.company, user_id=access.user.id)
        guide = connector.generate_guide(debits, payload.payment_date)
    except IntegrationError as error:
        db.commit()  # preserva os logs das chamadas
        raise HTTPException(status_code=502, detail=str(error))

    if not guide["external_id"]:
        db.commit()
        raise HTTPException(status_code=502, detail="A Receita Federal não devolveu o número da guia.")

    total = sum((Decimal(d.amount) for d in debits), Decimal("0"))
    record = TaxRecord(
        company_id=access.company_id, integration_id=integration.id, tax="cbs",
        record_type="guide", period=min(d.period for d in debits),
        external_id=guide["external_id"],
        amount=guide["amount"] if guide["amount"] else total,
        due_date=guide["due_date"], status="issued",
        description=f"Guia de {len(debits)} débito(s) de CBS",
        raw={**guide["raw"], "debitos": [d.external_id for d in debits], "codigoBarras": guide["barcode"]},
        synced_at=datetime.now(timezone.utc),
    )
    db.add(record)
    db.flush()
    record_event(
        db, action="tax.guide_generated", actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id, company_id=access.company_id,
        entity_type="tax_record", entity_id=record.id,
        details={"debits": len(debits), "external_id": record.external_id},
    )
    db.commit()
    db.refresh(record)
    return {
        "guide": TaxRecordOut.model_validate(record).model_dump(mode="json"),
        "barcode": guide["barcode"],
        "pdf_base64": guide["pdf_base64"],
        "disclaimer": DISCLAIMER,
    }
