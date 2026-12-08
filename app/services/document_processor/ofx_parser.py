"""
Extratos OFX: versao 1.x (SGML, tags sem fechamento) e 2.x (XML).

Le BANKACCTFROM (banco, agencia, conta), o periodo (DTSTART/DTEND),
o saldo (LEDGERBAL) e cada STMTTRN (FITID, DTPOSTED, TRNAMT, NAME/MEMO).
"""

import re
from decimal import Decimal

from app.services.document_processor.common import (
    ExtractionError,
    ExtractionResult,
    ParsedTransaction,
    clean_text,
    decode_text,
    find_counterparty_document,
    parse_amount,
    parse_date,
)


PARSER = "ofx_v1"

_TAG = re.compile(r"<([A-Z0-9.]+)>([^<\r\n]*)", re.IGNORECASE)


def _field(block: str, name: str) -> str | None:
    match = re.search(rf"<{name}>([^<\r\n]*)", block, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def _ofx_date(value: str):
    # 20261105, 20261105120000, 20261105120000[-3:BRT]
    digits = re.match(r"(\d{8})", value or "")
    if not digits:
        raise ValueError("data OFX inválida")
    return parse_date(digits.group(1))


def _ofx_amount(value: str) -> Decimal:
    value = (value or "").strip()
    # OFX usa ponto decimal, mas bancos brasileiros as vezes usam virgula.
    if re.fullmatch(r"[-+]?\d+(\.\d{1,2})?", value):
        return parse_amount(value)
    return parse_amount(value)


def parse(content: bytes) -> ExtractionResult:
    text = decode_text(content)

    body_start = text.upper().find("<OFX>")
    if body_start == -1:
        raise ExtractionError("Arquivo OFX sem bloco <OFX>.")
    body = text[body_start:]

    blocks = re.findall(r"<STMTTRN>(.*?)(?=<STMTTRN>|</STMTTRN>|</BANKTRANLIST>)", body, re.IGNORECASE | re.DOTALL)

    transactions: list[ParsedTransaction] = []
    seen_fitids: set[str] = set()
    duplicated_fitids: list[str] = []

    for index, block in enumerate(blocks, start=1):
        try:
            posted = _ofx_date(_field(block, "DTPOSTED") or "")
        except ValueError:
            raise ExtractionError(f"Lançamento {index}: data inválida.")

        try:
            amount = _ofx_amount(_field(block, "TRNAMT") or "")
        except ValueError:
            raise ExtractionError(f"Lançamento {index}: valor financeiro inválido.")

        name = _field(block, "NAME")
        memo = _field(block, "MEMO")
        description = clean_text(" - ".join(p for p in (memo, name) if p) or _field(block, "TRNTYPE") or "Lançamento")

        fitid = _field(block, "FITID")
        if fitid:
            if fitid in seen_fitids:
                duplicated_fitids.append(fitid)
            seen_fitids.add(fitid)

        trntype = (_field(block, "TRNTYPE") or "").lower() or None

        transactions.append(
            ParsedTransaction(
                transaction_date=posted,
                description=description,
                amount=amount,
                row_number=index,
                counterparty_name=clean_text(name, 200) if name else None,
                counterparty_document=find_counterparty_document(description),
                external_id=clean_text(fitid, 100) if fitid else None,
                transaction_type=trntype,
            )
        )

    if not transactions:
        raise ExtractionError("Nenhuma transação encontrada no OFX.")

    account_info = {
        "bank_code": (_field(body, "BANKID") or "")[-3:] or None,
        "branch": _field(body, "BRANCHID"),
        "account_number": _field(body, "ACCTID"),
        "account_type": _field(body, "ACCTTYPE"),
        "currency": _field(body, "CURDEF"),
    }

    fields: dict = {}
    for tag, key in (("DTSTART", "period_start"), ("DTEND", "period_end")):
        raw = _field(body, tag)
        if raw:
            try:
                fields[key] = _ofx_date(raw).isoformat()
            except ValueError:
                pass

    ledger = re.search(r"<LEDGERBAL>(.*?)(</LEDGERBAL>|<AVAILBAL>|</STMTRS>)", body, re.IGNORECASE | re.DOTALL)
    if ledger:
        try:
            fields["ledger_balance"] = str(_ofx_amount(_field(ledger.group(1), "BALAMT") or ""))
        except ValueError:
            pass

    issues = []
    if duplicated_fitids:
        issues.append(
            f"{len(duplicated_fitids)} lançamento(s) com identificador (FITID) repetido no arquivo."
        )
        fields["duplicated_fitids"] = duplicated_fitids[:50]

    return ExtractionResult(
        parser=PARSER,
        document_type="bank_statement",
        transactions=transactions,
        fields=fields,
        issues=issues,
        account_info={k: v for k, v in account_info.items() if v},
    )
