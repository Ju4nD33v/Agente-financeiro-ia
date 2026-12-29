import hashlib
import logging
import uuid
from datetime import date, datetime, timezone
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile
)
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.database import get_db
from app.models import (
    BankAccount,
    Document,
    DocumentProcessingRun,
    DocumentSource,
    DocumentStatus,
    FinancialEntry,
    FinancialSettlement,
    FiscalDocument,
    FiscalFinding,
    MembershipRole,
    Reconciliation,
    ReconciliationMatchItem,
    ProcessingRunStatus,
    Transaction,
)
from app.permissions import CompanyAccess, company_member, company_viewer, require_company_access
from app.schemas import ExtractionConfirmIn, ExtractionOut, ProcessingRunOut
from app.services.billing import check_quota, require_subscription
from app.services.document_processor import service as processor
from app.storage import LocalStorage
from app.validators import MAX_FILE_SIZE_BYTES, validate_and_identify_file

router = APIRouter(prefix="/documents", tags=["Documents"])
storage = LocalStorage(base_dir=get_settings().storage_dir)


async def _read_bounded(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Arquivo excede o limite de {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _document_out(document: Document, include_hash: bool = False) -> dict:
    data = {
        "id": str(document.id),
        "company_id": str(document.company_id),
        "original_name": document.original_name,
        "extension": document.extension,
        "source": document.source.value if document.source else None,
        "mime_type": document.mime_type,
        "size_bytes": document.size_bytes,
        "status": document.status.value,
        "bank_account_id": str(document.bank_account_id) if document.bank_account_id else None,
        "period_start": document.period_start,
        "period_end": document.period_end,
        "processed_at": document.processed_at,
        "processing_error": document.processing_error,
        "document_type": document.document_type,
        "integration_id": str(document.integration_id) if document.integration_id else None,
        "created_at": document.created_at,
    }

    if include_hash:
        data["file_hash"] = document.file_hash

    return data


def _get_document(db, access, document_id, lock=False) -> Document:
    query = select(Document).where(
        Document.id == document_id,
        Document.company_id == access.company_id,
    )

    if lock:
        query = query.with_for_update()

    document = db.scalar(query)

    if document is None:
        raise HTTPException(status_code=404, detail="Documento não encontrado.")

    return document


def _validate_upload_metadata(db, access, source, bank_account_id, period_start, period_end):
    if bank_account_id is not None:
        if source != DocumentSource.bank:
            raise HTTPException(
                status_code=422,
                detail="Conta bancária só pode ser informada para extratos (source=bank).",
            )

        account = db.scalar(
            select(BankAccount).where(
                BankAccount.id == bank_account_id,
                BankAccount.company_id == access.company_id,
                BankAccount.is_active.is_(True),
            )
        )

        if account is None:
            raise HTTPException(
                status_code=422,
                detail="Conta bancária não encontrada ou desativada nesta empresa.",
            )

    if period_start and period_end and period_start > period_end:
        raise HTTPException(
            status_code=422,
            detail="O início do período não pode ser posterior ao fim.",
        )


@router.post("/upload", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    source: DocumentSource = Form(...),
    bank_account_id: uuid.UUID | None = Form(default=None),
    period_start: date | None = Form(default=None),
    period_end: date | None = Form(default=None),
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    company_id = access.company_id

    check_quota(db, access.company.tenant_id, "documents_per_month")

    _validate_upload_metadata(db, access, source, bank_account_id, period_start, period_end)

    content = await _read_bounded(file, MAX_FILE_SIZE_BYTES)
    ext, mime_type = validate_and_identify_file(file.filename or "", content)
    if source == DocumentSource.fiscal or ext.lower() == ".xml":
        require_subscription(db, access.company.tenant_id, "conciliacao_fiscal")

    file_hash = hashlib.sha256(content).hexdigest()
    existing = db.scalar(
        select(Document).where(
            Document.company_id == company_id,
            Document.file_hash == file_hash,
        )
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Este documento já foi enviado anteriormente.",
                "existing_document_id": str(existing.id),
            },
        )

    doc_id = uuid.uuid4()
    storage_key = f"{company_id}/{doc_id}{ext}"
    storage.save(storage_key, content)

    document = Document(
        id=doc_id,
        company_id=company_id,
        original_name=(file.filename or "documento")[:255],
        extension=ext,
        source=source,
        mime_type=mime_type,
        size_bytes=len(content),
        file_hash=file_hash,
        storage_path=storage_key,
        status=DocumentStatus.received,
        bank_account_id=bank_account_id,
        period_start=period_start,
        period_end=period_end,
    )

    try:
        db.add(document)
        record_event(
            db,
            action="document.uploaded",
            actor_user_id=access.user.id,
            tenant_id=access.company.tenant_id,
            company_id=access.company_id,
            entity_type="document",
            entity_id=document.id,
            details={
                "original_name": document.original_name,
                "source": document.source,
                "size_bytes": document.size_bytes,
                "file_hash": document.file_hash,
                "bank_account_id": bank_account_id,
            },
        )
        db.commit()
        db.refresh(document)
    except IntegrityError as error:
        db.rollback()
        storage.delete(storage_key)

        # Outro upload do mesmo arquivo terminou primeiro.
        if "uq_documents_company_hash" in str(error.orig):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Este documento já foi enviado anteriormente.",
                },
            )

        raise HTTPException(status_code=500, detail="Erro ao registrar documento.")
    except Exception:
        db.rollback()
        storage.delete(storage_key)
        raise HTTPException(status_code=500, detail="Erro ao registrar documento.")

    return _document_out(document, include_hash=True)


@router.delete("/{document_id}", status_code=204)
def remove_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(require_company_access(MembershipRole.admin)),
    db: Session = Depends(get_db),
):
    """Retira uma importação avulsa sem excluir registros financeiros vinculados."""
    document = _get_document(db, access, document_id, lock=True)
    if document.integration_id or document.status == DocumentStatus.processing:
        raise HTTPException(409, "Não é possível retirar arquivos de integrações ou em processamento.")

    # Bloqueia os lançamentos enquanto verifica os vínculos, inclusive FKs com CASCADE.
    tx = select(Transaction.id).where(Transaction.document_id == document_id)
    db.execute(tx.order_by(Transaction.id).with_for_update()).all()
    links = (
        select(Reconciliation.id).where(
            (Reconciliation.bank_document_id == document_id) | (Reconciliation.accounting_document_id == document_id)
        ),
        select(FiscalDocument.id).where(FiscalDocument.document_id == document_id),
        select(FinancialEntry.id).where(FinancialEntry.source_document_id == document_id),
        select(FinancialSettlement.id).where(FinancialSettlement.transaction_id.in_(tx)),
        select(FiscalFinding.id).where(FiscalFinding.transaction_id.in_(tx)),
        select(ReconciliationMatchItem.match_id).where(ReconciliationMatchItem.transaction_id.in_(tx)),
    )
    if any(db.scalar(select(query.exists())) for query in links):
        raise HTTPException(409, "Documento vinculado a conciliação, baixa ou registro financeiro ou fiscal. O histórico foi mantido.")

    key = document.storage_path
    record_event(
        db, action="document.removed", actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id, company_id=access.company_id,
        entity_type="document", entity_id=document_id,
        details={"file_hash": document.file_hash, "source": document.source},
    )
    db.delete(document)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "O documento possui vínculos e não pode ser retirado.")
    # Só exclui o arquivo após a confirmação do banco.
    try:
        storage.delete(key)
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Falha ao remover o arquivo privado de %s", document_id)
        return Response(status_code=202)
    return Response(status_code=204)


@router.get("/")
def list_documents(
    status: DocumentStatus | None = None,
    source: DocumentSource | None = None,
    document_type: str | None = None,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    # Busca somente documentos da empresa autorizada.
    query = select(Document).where(Document.company_id == access.company_id)
    if status:
        query = query.where(Document.status == status)
    if source:
        query = query.where(Document.source == source)
    if document_type:
        query = query.where(Document.document_type == document_type)

    documents = db.scalars(query.order_by(Document.created_at.desc())).all()

    return [_document_out(document) for document in documents]


@router.get("/{document_id}")
def read_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    document = _get_document(db, access, document_id)

    data = _document_out(document, include_hash=True)
    data["transactions_count"] = db.scalar(
        select(func.count(Transaction.id)).where(Transaction.document_id == document.id)
    )
    return data


@router.get(
    "/{document_id}/processing-runs",
    response_model=list[ProcessingRunOut],
)
def list_processing_runs(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    document = _get_document(db, access, document_id)

    return db.scalars(
        select(DocumentProcessingRun)
        .where(DocumentProcessingRun.document_id == document.id)
        .order_by(DocumentProcessingRun.started_at.desc())
    ).all()


@router.get("/{document_id}/download")
def download_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    document = _get_document(db, access, document_id)

    # Recupera o arquivo original do armazenamento privado.
    try:
        content = storage.read(document.storage_path)

    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Arquivo não encontrado no armazenamento.",
        )

    except ValueError:
        raise HTTPException(
            status_code=500,
            detail="Caminho de armazenamento inválido.",
        )

    # Acesso a documento financeiro fica registrado.
    record_event(
        db,
        action="document.downloaded",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type="document",
        entity_id=document.id,
    )
    db.commit()

    # Prepara o nome original para o download.
    filename = quote(document.original_name, safe="")

    return Response(
        content=content,
        media_type=document.mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{document_id}/process")
def process_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """
    Extrai os dados do documento (CSV, XLS/XLSX, OFX, XML de NF-e/NFS-e,
    PDF, JPG/PNG). Dados confiaveis sao gravados; os demais ficam em
    `review_required` para conferencia (POST /documents/{id}/confirm).
    """

    # Trava o documento: dois processamentos simultaneos sao serializados.
    document = _get_document(db, access, document_id, lock=True)

    if document.status in (DocumentStatus.extracted, DocumentStatus.review_required):
        raise HTTPException(
            status_code=409,
            detail=(
                "Este documento já foi processado."
                if document.status == DocumentStatus.extracted
                else "Este documento aguarda conferência: confirme ou descarte a extração."
            ),
        )

    try:
        return processor.process_document(
            db,
            document,
            company=access.company,
            user_id=access.user.id,
            storage=storage,
        )
    except processor.ProcessingFailure as failure:
        raise HTTPException(status_code=failure.status_code, detail=failure.message)


@router.get("/{document_id}/extraction", response_model=ExtractionOut)
def read_extraction(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    """Dados extraidos, problemas encontrados e o que aguarda confirmacao."""

    document = _get_document(db, access, document_id)
    data = document.extracted_data or {}
    if document.source == DocumentSource.fiscal or data.get("fiscal_documents"):
        require_subscription(db, access.company.tenant_id, "conciliacao_fiscal")

    return {
        "document_id": document.id,
        "status": document.status.value,
        "document_type": document.document_type,
        "confidence": document.extraction_confidence,
        "parser": data.get("parser"),
        "fields": data.get("fields") or {},
        "issues": data.get("issues") or [],
        "account_info": data.get("account_info") or {},
        "pending_transactions": data.get("transactions") or [],
        "pending_fiscal_documents": data.get("fiscal_documents") or [],
    }


@router.post("/{document_id}/confirm")
def confirm_extraction(
    document_id: uuid.UUID,
    data: ExtractionConfirmIn | None = None,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """
    Conferencia humana: grava os dados extraidos de um documento em
    revisao, com as correcoes enviadas (substituem as listas extraidas).
    """

    document = _get_document(db, access, document_id, lock=True)

    if document.status != DocumentStatus.review_required:
        raise HTTPException(
            status_code=409,
            detail="Somente documentos aguardando conferência podem ser confirmados.",
        )

    corrections = data.model_dump(exclude_none=True, mode="json") if data else {}

    try:
        return processor.confirm_extraction(
            db, document, company=access.company, user_id=access.user.id,
            corrections=corrections,
        )
    except processor.ProcessingFailure as failure:
        raise HTTPException(status_code=failure.status_code, detail=failure.message)


@router.post("/{document_id}/discard-extraction")
def discard_extraction(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    """Descarta a extracao em revisao; o documento pode ser reprocessado."""

    document = _get_document(db, access, document_id, lock=True)

    if document.status != DocumentStatus.review_required:
        raise HTTPException(status_code=409, detail="Não há extração aguardando conferência.")

    document.status = DocumentStatus.received
    document.extracted_data = None
    document.document_type = None
    document.extraction_confidence = None

    record_event(
        db,
        action="document.extraction_discarded",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type="document",
        entity_id=document.id,
    )
    db.commit()
    return {"document_id": str(document.id), "status": document.status.value}
