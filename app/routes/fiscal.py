"""Documentos fiscais (NF-e, NFC-e, NFS-e) e conciliacao fiscal."""

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db
from app.models import FiscalDocument, FiscalFinding, FiscalReconciliationRun
from app.permissions import CompanyAccess, Role, require_company_access
from app.schemas import (
    FindingDecisionIn,
    FiscalDocumentOut,
    FiscalFindingOut,
    FiscalReconciliationIn,
    FiscalReconciliationRunOut,
)
from app.services.fiscal import reconciliation as fiscal_reconciliation


router = APIRouter(prefix="/fiscal", tags=["Fiscal"])
plan_viewer = require_company_access(Role.user, feature="conciliacao_fiscal")
plan_member = require_company_access(Role.accountant, feature="conciliacao_fiscal")


@router.get("/documents", response_model=list[FiscalDocumentOut])
def list_fiscal_documents(
    direction: str | None = Query(default=None, pattern="^(inbound|outbound|unrelated)$"),
    model: str | None = Query(default=None, pattern="^(nfe|nfce|nfse)$"),
    issued_from: date | None = None,
    issued_to: date | None = None,
    counterparty_document: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    query = select(FiscalDocument).where(FiscalDocument.company_id == access.company_id)
    if direction:
        query = query.where(FiscalDocument.direction == direction)
    if model:
        query = query.where(FiscalDocument.model == model)
    if issued_from:
        query = query.where(FiscalDocument.issue_date >= issued_from)
    if issued_to:
        query = query.where(FiscalDocument.issue_date <= issued_to)
    if counterparty_document:
        query = query.where(
            (FiscalDocument.issuer_document == counterparty_document)
            | (FiscalDocument.recipient_document == counterparty_document)
        )
    return db.scalars(
        query.order_by(FiscalDocument.issue_date.desc().nulls_last(), FiscalDocument.created_at.desc())
        .offset(offset).limit(limit)
    ).all()


@router.get("/documents/{fiscal_document_id}", response_model=FiscalDocumentOut)
def read_fiscal_document(
    fiscal_document_id: uuid.UUID,
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    fiscal = db.scalar(
        select(FiscalDocument).where(
            FiscalDocument.id == fiscal_document_id,
            FiscalDocument.company_id == access.company_id,
        )
    )
    if fiscal is None:
        raise HTTPException(status_code=404, detail="Documento fiscal não encontrado.")
    return fiscal


# ---------- conciliacao fiscal e tributaria (Modulo 4)

def _finding(db, access, finding_id) -> FiscalFinding:
    finding = db.scalar(
        select(FiscalFinding).where(
            FiscalFinding.id == finding_id, FiscalFinding.company_id == access.company_id
        ).with_for_update()
    )
    if finding is None:
        raise HTTPException(status_code=404, detail="Pendência não encontrada.")
    return finding


@router.post("/reconciliations", response_model=FiscalReconciliationRunOut, status_code=201)
def run_fiscal_reconciliation(
    payload: FiscalReconciliationIn,
    access: CompanyAccess = Depends(plan_member),
    db: Session = Depends(get_db),
):
    run = fiscal_reconciliation.run(db, access.company, payload.period_start, payload.period_end, access.user.id)
    record_event(
        db, action="fiscal_reconciliation.executed", actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id, company_id=access.company_id,
        entity_type="fiscal_reconciliation_run", entity_id=run.id, details=run.summary,
    )
    db.commit()
    db.refresh(run)
    return run


@router.get("/reconciliations", response_model=list[FiscalReconciliationRunOut])
def list_fiscal_reconciliations(
    limit: int = Query(50, ge=1, le=200),
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(FiscalReconciliationRun)
        .where(FiscalReconciliationRun.company_id == access.company_id)
        .order_by(FiscalReconciliationRun.started_at.desc()).limit(limit)
    ).all()


@router.get("/findings", response_model=list[FiscalFindingOut])
def list_findings(
    status: str | None = Query("open", pattern="^(open|resolved|dismissed|all)$"),
    finding_type: str | None = None,
    severity: str | None = Query(None, pattern="^(low|medium|high)$"),
    period_start: date | None = None,
    period_end: date | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    query = select(FiscalFinding).where(FiscalFinding.company_id == access.company_id)
    if status and status != "all":
        query = query.where(FiscalFinding.status == status)
    if finding_type:
        query = query.where(FiscalFinding.finding_type == finding_type)
    if severity:
        query = query.where(FiscalFinding.severity == severity)
    if period_start:
        query = query.where(FiscalFinding.reference_date >= period_start)
    if period_end:
        query = query.where(FiscalFinding.reference_date <= period_end)
    severity_order = case({"high": 0, "medium": 1, "low": 2}, value=FiscalFinding.severity)
    return db.scalars(
        query.order_by(severity_order, FiscalFinding.reference_date.desc(), FiscalFinding.id)
        .limit(limit).offset(offset)
    ).all()


def _decide(db, access, finding_id, new_status, note, require_note=False):
    finding = _finding(db, access, finding_id)
    if new_status == "open":
        if finding.status == "open":
            raise HTTPException(status_code=409, detail="A pendência já está aberta.")
    elif finding.status != "open":
        raise HTTPException(status_code=409, detail="A pendência não está aberta.")
    if require_note and not (note or "").strip():
        raise HTTPException(status_code=422, detail="Informe o motivo.")

    previous = finding.status
    finding.status = new_status
    if new_status == "open":
        finding.resolved_at = None
        finding.resolved_by = None
        finding.resolution_note = None
    else:
        finding.resolved_at = datetime.now(timezone.utc)
        finding.resolved_by = access.user.id
        finding.resolution_note = note
    record_event(
        db, action=f"fiscal_finding.{new_status if new_status != 'open' else 'reopened'}",
        actor_user_id=access.user.id, tenant_id=access.company.tenant_id, company_id=access.company_id,
        entity_type="fiscal_finding", entity_id=finding.id,
        details={"from": previous, "to": new_status, "note": note},
    )
    db.commit()
    db.refresh(finding)
    return finding


@router.post("/findings/{finding_id}/resolve", response_model=FiscalFindingOut)
def resolve_finding(
    finding_id: uuid.UUID, payload: FindingDecisionIn,
    access: CompanyAccess = Depends(plan_member), db: Session = Depends(get_db),
):
    return _decide(db, access, finding_id, "resolved", payload.note)


@router.post("/findings/{finding_id}/dismiss", response_model=FiscalFindingOut)
def dismiss_finding(
    finding_id: uuid.UUID, payload: FindingDecisionIn,
    access: CompanyAccess = Depends(plan_member), db: Session = Depends(get_db),
):
    return _decide(db, access, finding_id, "dismissed", payload.note, require_note=True)


@router.post("/findings/{finding_id}/reopen", response_model=FiscalFindingOut)
def reopen_finding(
    finding_id: uuid.UUID, payload: FindingDecisionIn,
    access: CompanyAccess = Depends(plan_member), db: Session = Depends(get_db),
):
    return _decide(db, access, finding_id, "open", payload.note)
