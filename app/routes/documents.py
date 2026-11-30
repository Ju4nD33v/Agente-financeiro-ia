import hashlib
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
    ProcessingRunStatus,
    Transaction,
)
from app.permissions import CompanyAccess, company_member
from app.schemas import ProcessingRunOut
from app.services.transaction_parser import parse_csv_transactions
from app.storage import LocalStorage
from app.validators import MAX_FILE_SIZE_BYTES, validate_and_identify_file

router = APIRouter(prefix="/documents", tags=["Documents"])
storage = LocalStorage(base_dir=get_settings().storage_dir)

CSV_PARSER = "csv_v1"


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

    _validate_upload_metadata(db, access, source, bank_account_id, period_start, period_end)

    content = await _read_bounded(file, MAX_FILE_SIZE_BYTES)
    ext, mime_type = validate_and_identify_file(file.filename or "", content)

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


@router.get("/")
def list_documents(
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    # Busca somente documentos da empresa autorizada.
    documents = db.scalars(
        select(Document)
        .where(Document.company_id == access.company_id)
        .order_by(Document.created_at.desc())
    ).all()

    return [_document_out(document) for document in documents]


@router.get("/{document_id}")
def read_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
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
    access: CompanyAccess = Depends(company_member),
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
    access: CompanyAccess = Depends(company_member),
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


class ProcessingFailure(Exception):
    """Falha esperada de processamento, com mensagem segura para o usuario."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _check_declared_period(document: Document, parsed) -> None:
    for item in parsed:
        if document.period_start and item.transaction_date < document.period_start:
            raise ProcessingFailure(
                f"Linha {item.row_number}: data {item.transaction_date.isoformat()} "
                "anterior ao período informado."
            )
        if document.period_end and item.transaction_date > document.period_end:
            raise ProcessingFailure(
                f"Linha {item.row_number}: data {item.transaction_date.isoformat()} "
                "posterior ao período informado."
            )


@router.post("/{document_id}/process")
def process_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    # Trava o documento: dois processamentos simultaneos sao serializados.
    document = _get_document(db, access, document_id, lock=True)

    # Impede o processamento de documentos já extraídos.
    if document.status == DocumentStatus.extracted:
        raise HTTPException(
            status_code=409,
            detail="Este documento já foi processado.",
        )

    # Nesta versão, somente CSV é processado.
    if document.extension.lower() != ".csv":
        raise HTTPException(
            status_code=415,
            detail="O processamento está disponível somente para arquivos CSV.",
        )

    started_at = datetime.now(timezone.utc)

    try:
        try:
            content = storage.read(document.storage_path)
        except FileNotFoundError:
            raise ProcessingFailure("Arquivo original não encontrado no armazenamento.", 404)
        except ValueError:
            raise ProcessingFailure("Caminho de armazenamento inválido.", 500)

        try:
            parsed = parse_csv_transactions(content)
        except ValueError as error:
            raise ProcessingFailure(str(error))

        _check_declared_period(document, parsed)

    except ProcessingFailure as failure:
        # A falha fica registrada no documento e no historico.
        document.status = DocumentStatus.error
        document.processing_error = failure.message[:1000]

        db.add(DocumentProcessingRun(
            document_id=document.id,
            triggered_by=access.user.id,
            parser=CSV_PARSER,
            status=ProcessingRunStatus.failed,
            error_message=failure.message[:1000],
            transactions_imported=0,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
        ))

        record_event(
            db,
            action="document.processing_failed",
            actor_user_id=access.user.id,
            tenant_id=access.company.tenant_id,
            company_id=access.company_id,
            entity_type="document",
            entity_id=document.id,
            details={"error": failure.message[:1000]},
        )

        db.commit()

        raise HTTPException(status_code=failure.status_code, detail=failure.message)

    # Converte os dados interpretados em registros do banco.
    transactions = [
        Transaction(
            document_id=document.id,
            transaction_date=item.transaction_date,
            description=item.description,
            amount=item.amount,
            row_number=item.row_number,
        )
        for item in parsed
    ]

    finished_at = datetime.now(timezone.utc)

    db.add_all(transactions)

    document.status = DocumentStatus.extracted
    document.processing_error = None
    document.processed_at = finished_at
    document.period_start = document.period_start or min(t.transaction_date for t in parsed)
    document.period_end = document.period_end or max(t.transaction_date for t in parsed)

    db.add(DocumentProcessingRun(
        document_id=document.id,
        triggered_by=access.user.id,
        parser=CSV_PARSER,
        status=ProcessingRunStatus.succeeded,
        transactions_imported=len(transactions),
        started_at=started_at,
        finished_at=finished_at,
    ))

    record_event(
        db,
        action="document.processed",
        actor_user_id=access.user.id,
        tenant_id=access.company.tenant_id,
        company_id=access.company_id,
        entity_type="document",
        entity_id=document.id,
        details={"transactions_imported": len(transactions)},
    )

    db.commit()

    return {
        "message": "Documento processado com sucesso.",
        "document_id": str(document.id),
        "status": document.status.value,
        "transactions_imported": len(transactions),
        "period_start": document.period_start,
        "period_end": document.period_end,
    }
