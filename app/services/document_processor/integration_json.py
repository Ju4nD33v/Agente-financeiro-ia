"""
Formato JSON normalizado gerado pelas integracoes (Open Finance, ERP).
Nao e aceito em upload manual: so e criado pelos conectores.

{"format": "transactions_v1", "transactions": [
  {"date": "2026-11-05", "description": "...", "amount": "-10.00",
   "external_id": "...", "counterparty_name": "...", "counterparty_document": "..."}
]}
"""

import json

from app.services.document_processor.common import (
    ExtractionError,
    ExtractionResult,
    ParsedTransaction,
    clean_text,
    normalize_document_number,
    parse_amount,
    parse_date,
)


FORMAT = "transactions_v1"


def build(transactions: list[dict], metadata: dict | None = None) -> bytes:
    return json.dumps(
        {"format": FORMAT, "metadata": metadata or {}, "transactions": transactions},
        ensure_ascii=False, default=str,
    ).encode()


def parse(content: bytes, source: str | None = None) -> ExtractionResult:
    try:
        payload = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        raise ExtractionError("JSON inválido.")

    if not isinstance(payload, dict) or payload.get("format") != FORMAT:
        raise ExtractionError("Formato JSON não reconhecido.")

    transactions = []
    for index, item in enumerate(payload.get("transactions") or [], start=1):
        try:
            amount = parse_amount(item["amount"])
            transaction_date = parse_date(item["date"])
        except (KeyError, ValueError):
            raise ExtractionError(f"Lançamento {index}: data ou valor inválido.")
        transactions.append(ParsedTransaction(
            transaction_date=transaction_date,
            description=clean_text(item.get("description") or "Lançamento") ,
            amount=amount,
            row_number=index,
            counterparty_name=clean_text(item.get("counterparty_name"), 200) or None,
            counterparty_document=normalize_document_number(item.get("counterparty_document")),
            external_id=clean_text(item.get("external_id"), 100) or None,
            transaction_type=item.get("type") or ("credit" if amount > 0 else "debit"),
        ))

    if not transactions:
        raise ExtractionError("Nenhuma transação no lote.")

    return ExtractionResult(
        parser="integration_json_v1",
        document_type="bank_statement" if source == "bank" else "accounting_ledger",
        transactions=transactions,
        fields={"metadata": payload.get("metadata") or {}},
    )
