import hashlib
import uuid
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from urllib.parse import quote
from fastapi.responses import Response

from app.audit import record_event
from app.config import get_settings
from app.database import get_db
from app.models import (
    Document,
    DocumentStatus,
    DocumentSource,
    Transaction
)
from app.permissions import CompanyAccess, company_member
from app.services.transaction_parser import parse_csv_transactions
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


@router.post("/upload", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    source: DocumentSource = Form(...),
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    company_id = access.company_id
    content = await _read_bounded(file, MAX_FILE_SIZE_BYTES)
    ext, mime_type = validate_and_identify_file(file.filename or "", content)

    file_hash = hashlib.sha256(content).hexdigest()
    existing = (
        db.query(Document)
        .filter(Document.company_id == company_id, Document.file_hash == file_hash)
        .first()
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

    return {
        "id": str(document.id),
        "source": document.source.value,
        "company_id": str(document.company_id),
        "original_name": document.original_name,
        "mime_type": document.mime_type,
        "size_bytes": document.size_bytes,
        "file_hash": document.file_hash,
        "status": document.status.value,
        "created_at": document.created_at,
    }

@router.get("/")
def list_documents(
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    x_company_id = access.company_id

    # Busca somente documentos da empresa autorizada.
    documents = (
        db.query(Document)
        .filter(Document.company_id == x_company_id)
        .order_by(Document.created_at.desc())
        .all()
    )

    return [
        {
            "id": str(document.id),
            "company_id": str(document.company_id),
            "original_name": document.original_name,
            "extension": document.extension,
            "source": document.source.value if document.source else None,
            "mime_type": document.mime_type,
            "size_bytes": document.size_bytes,
            "status": document.status.value,
            "created_at": document.created_at,
        }
        for document in documents
    ]


@router.get("/{document_id}/download")
def download_document(
    document_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    x_company_id = access.company_id

    # Busca o documento exclusivamente dentro da empresa autorizada.
    document = (
        db.query(Document)
        .filter(
            Document.id == document_id,
            Document.company_id == x_company_id,
        )
        .first()
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Documento não encontrado.",
        )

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
    company_id = access.company_id

    # Busca o documento somente dentro da empresa autorizada.
    document = (
        db.query(Document)
        .filter(
            Document.id == document_id,
            Document.company_id == company_id,
        )
        .first()
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Documento não encontrado.",
        )

    # Impede o processamento de documentos já extraídos.
    if document.status == DocumentStatus.extracted:
        raise HTTPException(
            status_code=409,
            detail="Este documento já foi processado.",
        )

    # Nesta primeira versão, somente CSV é processado.
    if document.extension.lower() != ".csv":
        raise HTTPException(
            status_code=415,
            detail="O processamento está disponível somente para arquivos CSV.",
        )

    # Recupera o arquivo original.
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

    # Interpreta e valida as transações.
    try:
        parsed_transactions = parse_csv_transactions(content)

    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail=str(error),
        )

    # Impede duplicação caso já existam transações vinculadas.
    existing_transactions = (
        db.query(Transaction)
        .filter(Transaction.document_id == document.id)
        .first()
    )

    if existing_transactions:
        raise HTTPException(
            status_code=409,
            detail="Já existem transações vinculadas a este documento.",
        )

    # Converte os dados interpretados em registros do banco.
    transactions = [
        Transaction(
            document_id=document.id,
            transaction_date=item.transaction_date,
            description=item.description,
            amount=item.amount,
            row_number=item.row_number,
        )
        for item in parsed_transactions
    ]

    try:
        db.add_all(transactions)

        document.status = DocumentStatus.extracted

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

    except Exception:
        db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Erro ao salvar as transações no banco de dados.",
        )

    return {
        "message": "Documento processado com sucesso.",
        "document_id": str(document.id),
        "status": document.status.value,
        "transactions_imported": len(transactions),
    }