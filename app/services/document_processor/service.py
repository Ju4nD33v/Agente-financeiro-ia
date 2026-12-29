"""
Processamento e gravacao de documentos.

- `process_document`: le o arquivo, extrai, valida e grava (ou deixa em
  revisao humana). Registra historico, auditoria e consumo de IA.
- `confirm_extraction`: o usuario confere (e corrige) os dados de um
  documento em revisao; so entao viram transacoes/documentos fiscais.

Usado pelas rotas e pelas integracoes (Open Finance, ERP).
"""

import re
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import (
    BankAccount,
    Company,
    Document,
    DocumentProcessingRun,
    DocumentSource,
    DocumentStatus,
    FiscalDocument,
    ProcessingRunStatus,
    Transaction,
)
from app.services.ai.usage import record_ai_usage
from app.services.billing import require_subscription
from app.services.document_processor.common import ExtractionError, ExtractionResult
from app.services.document_processor.extractors import extract


class ProcessingFailure(Exception):
    """Falha esperada de processamento, com mensagem segura para o usuario."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ------------------------------------------------------------ serializacao

def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def result_payload(result: ExtractionResult) -> dict:
    return _jsonable({
        "parser": result.parser,
        "document_type": result.document_type,
        "fields": result.fields,
        "issues": result.issues,
        "account_info": result.account_info,
        "transactions": [asdict(t) for t in result.transactions],
        "fiscal_documents": [
            {k: v for k, v in asdict(f).items()} for f in result.fiscal_documents
        ],
    })


def _to_decimal(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _to_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


# ------------------------------------------------------------ validacoes

def _check_declared_period(document: Document, transactions: list[dict]) -> None:
    for item in transactions:
        tx_date = _to_date(item["transaction_date"])
        if document.period_start and tx_date < document.period_start:
            raise ProcessingFailure(
                f"Linha {item['row_number']}: data {tx_date.isoformat()} "
                "anterior ao período informado."
            )
        if document.period_end and tx_date > document.period_end:
            raise ProcessingFailure(
                f"Linha {item['row_number']}: data {tx_date.isoformat()} "
                "posterior ao período informado."
            )


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _account_mismatch(db: Session, document: Document, account_info: dict) -> str | None:
    """Conta do OFX diferente da conta bancaria informada no envio."""

    if not document.bank_account_id or not account_info.get("account_number"):
        return None

    account = db.get(BankAccount, document.bank_account_id)
    if account is None:
        return None

    file_number = _digits(account_info["account_number"]).lstrip("0")
    registered = _digits(account.account_number).lstrip("0")

    if file_number and registered and not (
        file_number.startswith(registered[:-1] or registered)
        or registered.startswith(file_number[:-1] or file_number)
    ):
        return (
            "A conta do arquivo (" + account_info["account_number"] + ") parece diferente "
            "da conta bancária informada no envio."
        )
    return None


def _duplicate_transactions(db: Session, document: Document, transactions: list[dict]) -> list[str]:
    """Lancamentos que ja existem em outros documentos da empresa."""

    issues = []
    external_ids = [t["external_id"] for t in transactions if t.get("external_id")]

    if external_ids and document.source == DocumentSource.bank:
        query = (
            select(func.count(Transaction.id))
            .join(Document, Document.id == Transaction.document_id)
            .where(
                Document.company_id == document.company_id,
                Document.id != document.id,
                Document.source == DocumentSource.bank,
                Transaction.external_id.in_(external_ids),
            )
        )
        if document.bank_account_id:
            query = query.where(Document.bank_account_id == document.bank_account_id)
        repeated = db.scalar(query)
        if repeated:
            issues.append(
                f"{repeated} lançamento(s) com identificador já importado em outro extrato "
                "(possível duplicidade)."
            )
        return issues

    if not transactions:
        return issues

    keys = {
        (_to_date(t["transaction_date"]), _to_decimal(t["amount"]), t["description"])
        for t in transactions
    }
    dates = [k[0] for k in keys]
    existing = db.execute(
        select(Transaction.transaction_date, Transaction.amount, Transaction.description)
        .join(Document, Document.id == Transaction.document_id)
        .where(
            Document.company_id == document.company_id,
            Document.id != document.id,
            Document.source == document.source,
            Transaction.transaction_date.between(min(dates), max(dates)),
        )
    ).all()
    repeated = len(keys & {(d, Decimal(a), desc) for d, a, desc in existing})
    if repeated and repeated >= max(1, int(len(keys) * 0.8)):
        issues.append(
            f"{repeated} de {len(keys)} lançamentos já existem em outro documento "
            "(possível arquivo duplicado)."
        )
    return issues


def _direction(company: Company, issuer: str | None, recipient: str | None) -> str:
    cnpj = company.cnpj or ""
    root = cnpj[:8]
    if issuer and (issuer == cnpj or (len(issuer) == 14 and issuer[:8] == root)):
        return "outbound"
    if recipient and (recipient == cnpj or (len(recipient) == 14 and recipient[:8] == root)):
        return "inbound"
    return "unrelated"


# ------------------------------------------------------------ gravacao

def _materialize(db: Session, document: Document, company: Company, payload: dict) -> dict:
    transactions = payload.get("transactions") or []
    fiscal_documents = payload.get("fiscal_documents") or []
    if fiscal_documents:
        require_subscription(db, company.tenant_id, "conciliacao_fiscal")

    if transactions and document.source == DocumentSource.fiscal:
        raise ProcessingFailure(
            "O arquivo contém lançamentos financeiros: envie-o como extrato "
            "(source=bank) ou registro contábil (source=accounting)."
        )

    _check_declared_period(document, transactions)

    for index, item in enumerate(transactions, start=1):
        db.add(
            Transaction(
                document_id=document.id,
                transaction_date=_to_date(item["transaction_date"]),
                description=str(item["description"])[:500],
                amount=_to_decimal(item["amount"]),
                row_number=int(item.get("row_number") or index),
                counterparty_name=(item.get("counterparty_name") or None),
                counterparty_document=(item.get("counterparty_document") or None),
                external_id=(item.get("external_id") or None),
                transaction_type=(item.get("transaction_type") or None),
            )
        )

    for item in fiscal_documents:
        access_key = item.get("access_key") or None
        if access_key:
            existing = db.scalar(
                select(FiscalDocument).where(
                    FiscalDocument.company_id == document.company_id,
                    FiscalDocument.model == item["model"],
                    FiscalDocument.access_key == access_key,
                )
            )
            if existing is not None:
                raise ProcessingFailure(
                    f"Este documento fiscal (chave {access_key}) já foi importado.", 409
                )

        direction = _direction(company, item.get("issuer_document"), item.get("recipient_document"))
        db.add(
            FiscalDocument(
                company_id=document.company_id,
                document_id=document.id,
                model=item["model"],
                access_key=access_key,
                number=item.get("number"),
                series=item.get("series"),
                issue_date=_to_date(item.get("issue_date")),
                issuer_document=item.get("issuer_document"),
                issuer_name=item.get("issuer_name"),
                recipient_document=item.get("recipient_document"),
                recipient_name=item.get("recipient_name"),
                direction=direction,
                total_amount=_to_decimal(item["total_amount"]),
                taxes=item.get("taxes") or None,
                installments=item.get("installments") or None,
                description=item.get("description"),
                status="cancelled" if item.get("cancelled") else "active",
            )
        )

    dates = [_to_date(t["transaction_date"]) for t in transactions]
    dates += [_to_date(f.get("issue_date")) for f in fiscal_documents if f.get("issue_date")]
    if dates:
        document.period_start = document.period_start or min(dates)
        document.period_end = document.period_end or max(dates)

    return {
        "transactions_imported": len(transactions),
        "fiscal_documents_imported": len(fiscal_documents),
    }


def _record_run(db, document, user_id, parser, status, started_at, imported=0, error=None):
    db.add(DocumentProcessingRun(
        document_id=document.id,
        triggered_by=user_id,
        parser=parser,
        status=status,
        error_message=error[:1000] if error else None,
        transactions_imported=imported,
        started_at=started_at,
        finished_at=datetime.now(timezone.utc),
    ))


def _fail(db, document, company, user_id, parser, started_at, failure: ProcessingFailure):
    document.status = DocumentStatus.error
    document.processing_error = failure.message[:1000]
    _record_run(db, document, user_id, parser, ProcessingRunStatus.failed, started_at,
                error=failure.message)
    record_event(
        db,
        action="document.processing_failed",
        actor_user_id=user_id,
        tenant_id=company.tenant_id,
        company_id=company.id,
        entity_type="document",
        entity_id=document.id,
        details={"error": failure.message[:1000], "parser": parser},
    )
    db.commit()
    raise failure


def process_document(
    db: Session,
    document: Document,
    *,
    company: Company,
    user_id,
    storage,
    content: bytes | None = None,
    ai_client=None,
) -> dict:
    """Processa e faz commit. Levanta ProcessingFailure (ja registrada)."""

    settings = get_settings()
    started_at = datetime.now(timezone.utc)
    parser = f"{document.extension.lstrip('.').lower()}_auto"

    try:
        if content is None:
            try:
                content = storage.read(document.storage_path)
            except FileNotFoundError:
                raise ProcessingFailure("Arquivo original não encontrado no armazenamento.", 404)
            except ValueError:
                raise ProcessingFailure("Caminho de armazenamento inválido.", 500)

        try:
            result, ai_response = extract(
                content=content,
                extension=document.extension,
                mime_type=document.mime_type,
                filename=document.original_name,
                source=document.source.value if document.source else None,
                settings=settings,
                ai_client=ai_client,
            )
        except ExtractionError as error:
            raise ProcessingFailure(str(error))

        parser = result.parser

        if ai_response is not None:
            failed = isinstance(ai_response, Exception)
            record_ai_usage(
                db,
                feature="document_extraction",
                status="failed" if failed else "succeeded",
                model=settings.openai_model,
                company_id=company.id,
                user_id=user_id,
                input_tokens=0 if failed else ai_response.input_tokens,
                output_tokens=0 if failed else ai_response.output_tokens,
                entity_id=document.id,
                error=str(ai_response) if failed else None,
            )

        payload = result_payload(result)
        if payload["fiscal_documents"]:
            require_subscription(db, company.tenant_id, "conciliacao_fiscal")

        mismatch = _account_mismatch(db, document, result.account_info)
        if mismatch:
            payload["issues"].append(mismatch)

        payload["issues"] += _duplicate_transactions(db, document, payload["transactions"])

        document.document_type = result.document_type
        document.extraction_confidence = result.confidence

        if result.needs_review:
            # Valida ja o que der (periodo) para nao deixar revisar algo invalido.
            if document.source == DocumentSource.fiscal and payload["transactions"]:
                raise ProcessingFailure(
                    "O arquivo contém lançamentos financeiros: envie-o como extrato "
                    "(source=bank) ou registro contábil (source=accounting)."
                )
            document.extracted_data = payload
            document.status = DocumentStatus.review_required
            document.processing_error = None
            imported = {"transactions_imported": 0, "fiscal_documents_imported": 0}
        else:
            stored = {k: v for k, v in payload.items() if k not in ("transactions", "fiscal_documents")}
            imported = _materialize(db, document, company, payload)
            document.extracted_data = stored
            document.status = DocumentStatus.extracted
            document.processing_error = None
            document.processed_at = datetime.now(timezone.utc)

    except ProcessingFailure as failure:
        db.rollback()
        _fail(db, document, company, user_id, parser, started_at, failure)

    _record_run(db, document, user_id, parser, ProcessingRunStatus.succeeded, started_at,
                imported=imported["transactions_imported"])

    record_event(
        db,
        action="document.processed",
        actor_user_id=user_id,
        tenant_id=company.tenant_id,
        company_id=company.id,
        entity_type="document",
        entity_id=document.id,
        details={
            **imported,
            "parser": parser,
            "document_type": document.document_type,
            "status": document.status.value,
            "issues": len(document.extracted_data.get("issues") or []),
        },
    )

    db.commit()

    return {
        "message": (
            "Documento processado com sucesso."
            if document.status == DocumentStatus.extracted
            else "Dados extraídos: confira e confirme antes de gravar."
        ),
        "document_id": str(document.id),
        "status": document.status.value,
        "document_type": document.document_type,
        "parser": parser,
        **imported,
        "period_start": document.period_start,
        "period_end": document.period_end,
        "issues": document.extracted_data.get("issues") or [],
        "fields": document.extracted_data.get("fields") or {},
    }


def confirm_extraction(
    db: Session,
    document: Document,
    *,
    company: Company,
    user_id,
    corrections: dict | None = None,
) -> dict:
    """Grava os dados de um documento em revisao (com correcoes do usuario)."""

    data = dict(document.extracted_data or {})
    corrections = corrections or {}

    for key in ("transactions", "fiscal_documents"):
        if corrections.get(key) is not None:
            data[key] = _jsonable(corrections[key])

    if corrections.get("fields"):
        data["fields"] = {**(data.get("fields") or {}), **_jsonable(corrections["fields"])}

    if corrections.get("document_type"):
        data["document_type"] = corrections["document_type"]
        document.document_type = corrections["document_type"]

    started_at = datetime.now(timezone.utc)

    try:
        imported = _materialize(db, document, company, data)
    except ProcessingFailure:
        db.rollback()
        raise

    document.status = DocumentStatus.extracted
    document.processed_at = datetime.now(timezone.utc)
    document.extracted_data = {
        k: v for k, v in data.items() if k not in ("transactions", "fiscal_documents")
    } | {"confirmed_by": str(user_id), "corrected": bool(corrections)}

    _record_run(db, document, user_id, "human_confirmation", ProcessingRunStatus.succeeded,
                started_at, imported=imported["transactions_imported"])

    record_event(
        db,
        action="document.extraction_confirmed",
        actor_user_id=user_id,
        tenant_id=company.tenant_id,
        company_id=company.id,
        entity_type="document",
        entity_id=document.id,
        details={**imported, "corrected_fields": sorted(corrections)},
    )
    db.commit()
    return {"document_id": str(document.id), "status": document.status.value, **imported}
