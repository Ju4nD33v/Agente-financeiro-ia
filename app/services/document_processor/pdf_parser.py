"""
PDF com texto (extratos, boletos, DANFE, comprovantes).

PDFs sem texto (digitalizados) sao encaminhados para a extracao por IA
(ou ficam para preenchimento manual quando a IA estiver desligada).
"""

import io
import re
from decimal import Decimal

from app.services.document_processor import boleto
from app.services.document_processor.common import (
    ExtractionError,
    ExtractionResult,
    ParsedFiscalDocument,
    ParsedTransaction,
    clean_text,
    find_counterparty_document,
    find_documents,
    parse_amount,
    parse_date,
)


MAX_PAGES = 50
MIN_TEXT_CHARS = 40

_AMOUNT = r"-?\(?(?:R\$\s?)?\d{1,3}(?:\.\d{3})*,\d{2}\)?(?:\s?[DC](?![A-Za-z]))?"
_STATEMENT_LINE = re.compile(
    rf"^\s*(\d{{2}}/\d{{2}}(?:/\d{{2,4}})?)\s+(.+?)\s+({_AMOUNT})(?:\s+{_AMOUNT})?\s*$"
)
_ACCESS_KEY = re.compile(r"(?<!\d)((?:\d{4}\s?){10}\d{4})(?!\d)")
_DATE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
_MONEY = re.compile(r"R\$\s?(\d{1,3}(?:\.\d{3})*,\d{2})")


def extract_text(content: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise ExtractionError("PDF protegido por senha.")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractionError(f"PDF excede {MAX_PAGES} páginas.")
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError("PDF inválido ou corrompido.")


def _year_hint(text: str) -> int | None:
    years = re.findall(r"\b\d{2}/\d{2}/(\d{4})\b", text)
    return int(max(set(years), key=years.count)) if years else None


def _statement_transactions(text: str) -> list[ParsedTransaction]:
    year = _year_hint(text)
    transactions = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = _STATEMENT_LINE.match(line)
        if not match:
            continue
        raw_date, description, raw_amount = match.group(1), match.group(2), match.group(3)
        if re.match(r"(?i)saldo|total", description.strip()):
            continue
        if len(raw_date) == 5:
            if not year:
                continue
            raw_date = f"{raw_date}/{year}"
        try:
            transaction_date = parse_date(raw_date)
            amount = parse_amount(raw_amount)
        except ValueError:
            continue
        description = clean_text(description)
        transactions.append(
            ParsedTransaction(
                transaction_date=transaction_date,
                description=description,
                amount=amount,
                row_number=number,
                counterparty_document=find_counterparty_document(description),
                transaction_type="credit" if amount > 0 else "debit",
            )
        )
    return transactions


def _largest_amount(text: str) -> Decimal | None:
    values = []
    for raw in _MONEY.findall(text):
        try:
            values.append(parse_amount(raw))
        except ValueError:
            continue
    return max(values) if values else None


def _labeled_amount(text: str, *labels: str) -> Decimal | None:
    for label in labels:
        match = re.search(
            rf"(?is){label}\s*[:\-]?\s*(?:R\$)?\s*(\d{{1,3}}(?:\.\d{{3}})*,\d{{2}})", text
        )
        if match:
            try:
                return parse_amount(match.group(1))
            except ValueError:
                continue
    return None


def _labeled_date(text: str, *labels: str):
    for label in labels:
        match = re.search(rf"(?is){label}\s*[:\-]?\s*(\d{{2}}/\d{{2}}/\d{{4}})", text)
        if match:
            try:
                return parse_date(match.group(1))
            except ValueError:
                continue
    return None


def classify_text(text: str) -> str:
    upper = text.upper()
    if "DANFE" in upper or ("CHAVE DE ACESSO" in upper and _ACCESS_KEY.search(text)):
        return "nfe"
    if "NFS-E" in upper or "NOTA FISCAL DE SERVI" in upper or "NOTA FISCAL ELETRÔNICA DE SERVIÇO" in upper:
        return "nfse"
    if boleto.find_digitable_line(text):
        return "boleto"
    if "COMPROVANTE" in upper:
        return "payment_receipt"
    if "EXTRATO" in upper or len(_statement_transactions(text)) >= 2:
        return "bank_statement"
    return "unknown"


def _common_fields(text: str) -> dict:
    found = find_documents(text)
    fields = {"cnpjs": found["cnpjs"][:10], "cpfs": found["cpfs"][:10]}
    dates = _DATE.findall(text)
    if dates:
        fields["dates"] = list(dict.fromkeys(dates))[:10]
    return fields


def parse_text(text: str, source: str | None = None) -> ExtractionResult:
    doc_type = classify_text(text)
    fields = _common_fields(text)
    issues: list[str] = []

    if doc_type == "bank_statement":
        transactions = _statement_transactions(text)
        if not transactions:
            raise ExtractionError("Nenhuma transação identificada no extrato em PDF.")
        return ExtractionResult(
            parser="pdf_text_v1",
            document_type="bank_statement" if source != "accounting" else "accounting_ledger",
            transactions=transactions,
            fields=fields,
            # Extracao por layout de texto: o usuario confere antes.
            needs_review=True,
            issues=["Extrato lido de PDF: confira os lançamentos antes de confirmar."],
        )

    if doc_type == "boleto":
        line = boleto.find_digitable_line(text)
        data = boleto.decode(line)
        fields.update(data)
        amount = _labeled_amount(text, "valor do documento", r"\(=\) valor cobrado", "valor")
        if amount and "amount" not in fields:
            fields["amount"] = str(amount)
        due = _labeled_date(text, "vencimento")
        if due:
            fields["due_date"] = due.isoformat()
        if fields["cnpjs"]:
            fields["payee_document"] = fields["cnpjs"][0]
        for key, label in (("amount", "valor"), ("due_date", "vencimento")):
            if key not in fields:
                issues.append(f"Não foi possível identificar o {label} do boleto.")
        return ExtractionResult(
            parser="pdf_text_v1", document_type="boleto",
            fields=fields, issues=issues, needs_review=bool(issues),
        )

    if doc_type == "payment_receipt":
        amount = _labeled_amount(text, "valor pago", "valor da transfer[eê]ncia", "valor") or _largest_amount(text)
        paid = _labeled_date(text, "data do pagamento", "data da transfer[eê]ncia", "data") 
        if amount:
            fields["amount"] = str(amount)
        if paid:
            fields["payment_date"] = paid.isoformat()
        if "PIX" in text.upper():
            fields["payment_method"] = "pix"
        elif re.search(r"(?i)\bTED\b", text):
            fields["payment_method"] = "ted"
        if fields["cnpjs"] or fields["cpfs"]:
            fields["counterparty_document"] = (fields["cnpjs"] or fields["cpfs"])[0]
        for key, label in (("amount", "valor"), ("payment_date", "data do pagamento")):
            if key not in fields:
                issues.append(f"Não foi possível identificar o {label} do comprovante.")
        return ExtractionResult(
            parser="pdf_text_v1", document_type="payment_receipt",
            fields=fields, issues=issues, needs_review=bool(issues),
        )

    if doc_type in ("nfe", "nfse"):
        key_match = _ACCESS_KEY.search(text)
        access_key = re.sub(r"\s", "", key_match.group(1)) if key_match else None
        amount = _labeled_amount(
            text, "valor total da nota", "valor total do servi[cç]o", "valor l[ií]quido", "valor total"
        ) or _largest_amount(text)
        issue_date = _labeled_date(text, "data de emiss[aã]o", "emiss[aã]o") 
        cnpjs = fields["cnpjs"]
        if amount is None:
            raise ExtractionError("Não foi possível identificar o valor total da nota fiscal no PDF.")
        fiscal = ParsedFiscalDocument(
            model=doc_type,
            access_key=access_key,
            number=None,
            series=None,
            issue_date=issue_date,
            issuer_document=cnpjs[0] if cnpjs else None,
            issuer_name=None,
            recipient_document=(cnpjs[1] if len(cnpjs) > 1 else (fields["cpfs"] or [None])[0]),
            recipient_name=None,
            total_amount=amount,
        )
        return ExtractionResult(
            parser="pdf_text_v1", document_type=doc_type,
            fiscal_documents=[fiscal], fields=fields,
            # PDF de nota e uma representacao: o XML e a fonte oficial.
            needs_review=True,
            issues=["Nota fiscal lida do PDF (DANFE): confira os dados ou envie o XML."],
        )

    return ExtractionResult(
        parser="pdf_text_v1", document_type="unknown", fields=fields,
        needs_review=True,
        issues=["Tipo de documento não identificado. Informe os dados manualmente."],
    )


def has_text(text: str) -> bool:
    return len(re.sub(r"\s", "", text or "")) >= MIN_TEXT_CHARS
