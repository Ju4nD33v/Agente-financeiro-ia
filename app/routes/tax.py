"""Registros tributarios da CBS e guias (Modulo 3). Somente leitura dos dados oficiais."""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db
from app.models import Integration, TaxRecord
from app.permissions import CompanyAccess, Role, require_company_access
from app.schemas import GuideIn, TaxRecordOut
from app.services.integrations import registry
from app.services.integrations.base import IntegrationError
from app.services.tax import DISCLAIMER, cbs_summary


router = APIRouter(prefix="/tax", tags=["Tributos (CBS)"])
plan_viewer = require_company_access(Role.user, feature="receita_federal_cbs")
plan_member = require_company_access(Role.accountant, feature="receita_federal_cbs")

@router.get("/records", response_model=list[TaxRecordOut])
def list_records(
    record_type: str | None = Query(None, pattern="^(debit|credit|payment|acquirer_collection|guide)$"),
    status: str | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    tax: str = "cbs",
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    access: CompanyAccess = Depends(plan_viewer),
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


@router.get("/cbs/summary")
def summary(
    period_from: date | None = None,
    period_to: date | None = None,
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    return {"disclaimer": DISCLAIMER, "periods": cbs_summary(db, access.company_id, period_from, period_to)}


@router.post("/guides", status_code=201)
def generate_guide(
    payload: GuideIn,
    access: CompanyAccess = Depends(plan_member),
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
