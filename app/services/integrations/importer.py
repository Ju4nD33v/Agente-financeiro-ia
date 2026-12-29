"""Grava dados trazidos por integracoes como documentos do sistema."""

import hashlib
import uuid

from sqlalchemy import select

from app.models import Document, DocumentSource, DocumentStatus, Transaction
from app.services.billing import check_quota, requires_payment
from app.services.document_processor import integration_json
from app.services.document_processor import service as processor
from app.services.integrations.base import IntegrationContext, IntegrationError


def existing_external_ids(context: IntegrationContext, ids: list[str], source: DocumentSource) -> set[str]:
    if not ids:
        return set()
    query = (
        select(Transaction.external_id)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == context.company.id,
            Document.source == source,
            Transaction.external_id.in_(ids),
        )
    )
    if context.integration.bank_account_id and source == DocumentSource.bank:
        query = query.where(Document.bank_account_id == context.integration.bank_account_id)
    return set(context.db.scalars(query).all())


def _check_import_quota(context):
    if requires_payment():
        check_quota(context.db, context.company.tenant_id, "documents_per_month")


def import_transactions(
    context: IntegrationContext,
    transactions: list[dict],
    *,
    source: DocumentSource = DocumentSource.bank,
    name: str,
    metadata: dict | None = None,
) -> tuple[Document | None, int]:
    """
    Cria um documento JSON normalizado com as transacoes novas (sem as ja
    importadas, pelo identificador externo) e o processa.
    Devolve (documento, quantidade ignorada).
    """

    known = existing_external_ids(
        context, [t["external_id"] for t in transactions if t.get("external_id")], source
    )
    new = [t for t in transactions if not t.get("external_id") or t["external_id"] not in known]
    skipped = len(transactions) - len(new)

    if not new:
        return None, skipped

    _check_import_quota(context)
    content = integration_json.build(new, metadata)
    file_hash = hashlib.sha256(content).hexdigest()
    document_id = uuid.uuid4()
    key = f"{context.company.id}/{document_id}.json"
    context.storage.save(key, content)

    document = Document(
        id=document_id,
        company_id=context.company.id,
        original_name=name[:255],
        extension=".json",
        source=source,
        mime_type="application/json",
        size_bytes=len(content),
        file_hash=file_hash,
        storage_path=key,
        status=DocumentStatus.received,
        bank_account_id=context.integration.bank_account_id if source == DocumentSource.bank else None,
        integration_id=context.integration.id,
    )
    context.db.add(document)
    context.db.flush()

    try:
        processor.process_document(
            context.db, document, company=context.company, user_id=context.user_id,
            storage=context.storage, content=content,
        )
    except processor.ProcessingFailure as failure:
        raise IntegrationError(f"Lote importado com erro: {failure.message}")

    return document, skipped


def import_fiscal_xml(context: IntegrationContext, xml: bytes, name: str) -> tuple[str, Document | None]:
    """Importa um XML fiscal: 'created', 'duplicate' ou 'error'."""

    file_hash = hashlib.sha256(xml).hexdigest()
    exists = context.db.scalar(
        select(Document.id).where(Document.company_id == context.company.id, Document.file_hash == file_hash)
    )
    if exists:
        return "duplicate", None

    _check_import_quota(context)
    document_id = uuid.uuid4()
    key = f"{context.company.id}/{document_id}.xml"
    context.storage.save(key, xml)
    document = Document(
        id=document_id, company_id=context.company.id, original_name=name[:255],
        extension=".xml", source=DocumentSource.fiscal, mime_type="application/xml",
        size_bytes=len(xml), file_hash=file_hash, storage_path=key,
        status=DocumentStatus.received, integration_id=context.integration.id,
    )
    context.db.add(document)
    context.db.flush()
    try:
        processor.process_document(
            context.db, document, company=context.company, user_id=context.user_id,
            storage=context.storage, content=xml,
        )
    except processor.ProcessingFailure as failure:
        return ("duplicate" if failure.status_code == 409 else "error"), document
    return "created", document
