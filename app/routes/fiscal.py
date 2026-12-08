"""Documentos fiscais (NF-e, NFC-e, NFS-e) e conciliacao fiscal."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import FiscalDocument
from app.permissions import CompanyAccess, company_viewer
from app.schemas import FiscalDocumentOut


router = APIRouter(prefix="/fiscal", tags=["Fiscal"])


@router.get("/documents", response_model=list[FiscalDocumentOut])
def list_fiscal_documents(
    direction: str | None = Query(default=None, pattern="^(inbound|outbound|unrelated)$"),
    model: str | None = Query(default=None, pattern="^(nfe|nfce|nfse)$"),
    issued_from: date | None = None,
    issued_to: date | None = None,
    counterparty_document: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    access: CompanyAccess = Depends(company_viewer),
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
    access: CompanyAccess = Depends(company_viewer),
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
