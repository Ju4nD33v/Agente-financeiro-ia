import hashlib
import uuid
from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from sqlalchemy.orm import Session

from urllib.parse import quote
from fastapi.responses import Response

from app.database import get_db
from app.security import get_current_user

from app.models import (
    Document,
    DocumentStatus,
    Company,
    Membership,
    Tenant,
    User
)

from app.storage import LocalStorage
from app.validators import MAX_FILE_SIZE_BYTES, validate_and_identify_file

router = APIRouter(prefix="/documents", tags=["Documents"])
storage = LocalStorage(base_dir="private_storage")



def get_current_company_id(
    x_company_id: uuid.UUID = Header(..., alias="X-Company-Id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> uuid.UUID:

    # Procura uma empresa pertencente a uma organizacao
    # na qual o usuario possui um vinculo ativo.

    membership = (
        db.query(Membership)
        .join(
            Company,
            Company.tenant_id == Membership.tenant_id
        )
        .join(
            Tenant,
            Tenant.id == Company.tenant_id
        )
        .filter(
            Company.id == x_company_id,
            Membership.user_id == current_user.id,
            Company.is_active.is_(True),
            Tenant.is_active.is_(True)
        )
        .first()
    )

    # Impede acesso a empresas sem autorizacao
    if membership is None:

        raise HTTPException(
            status_code=404,
            detail="Empresa nao encontrada ou sem acesso."
        )

    # Usuarios somente de consulta nao podem enviar documentos
    if membership.role not in {"owner", "admin", "accountant"}:

        raise HTTPException(
            status_code=403,
            detail="Seu perfil nao permite enviar documentos."
        )

    return x_company_id



async def _read_bounded(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail="Arquivo excede o limite de 10 MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/upload", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    company_id: uuid.UUID = Depends(get_current_company_id),
    db: Session = Depends(get_db),
):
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
        mime_type=mime_type,
        size_bytes=len(content),
        file_hash=file_hash,
        storage_path=storage_key,
        status=DocumentStatus.received,
    )

    try:
        db.add(document)
        db.commit()
        db.refresh(document)
    except Exception:
        db.rollback()
        storage.delete(storage_key)
        raise HTTPException(status_code=500, detail="Erro ao registrar documento.")

    return {
        "id": str(document.id),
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
    x_company_id: uuid.UUID = Header(..., alias="X-Company-Id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Verifica se o usuário tem acesso à empresa.
    company = (
        db.query(Company)
        .join(Membership, Membership.tenant_id == Company.tenant_id)
        .join(Tenant, Tenant.id == Company.tenant_id)
        .filter(
            Company.id == x_company_id,
            Membership.user_id == current_user.id,
            Company.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
        .first()
    )

    if company is None:
        raise HTTPException(
            status_code=404,
            detail="Empresa nao encontrada ou sem acesso.",
        )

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
    x_company_id: uuid.UUID = Header(..., alias="X-Company-Id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Verifica se o usuário possui acesso à empresa.
    company = (
        db.query(Company)
        .join(Membership, Membership.tenant_id == Company.tenant_id)
        .join(Tenant, Tenant.id == Company.tenant_id)
        .filter(
            Company.id == x_company_id,
            Membership.user_id == current_user.id,
            Company.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
        .first()
    )

    if company is None:
        raise HTTPException(
            status_code=404,
            detail="Empresa não encontrada ou sem acesso.",
        )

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
