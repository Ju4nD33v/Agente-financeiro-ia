"""CSV com delimitador, codificacao e formatos de data/valor variados."""

import csv
import io

from app.services.document_processor.common import (
    ExtractionError,
    ExtractionResult,
    decode_text,
)
from app.services.document_processor.tabular import find_header_and_parse


PARSER = "csv_v2"

DELIMITERS = [",", ";", "\t", "|"]


def _detect_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:30])
    try:
        return csv.Sniffer().sniff(sample, delimiters="".join(DELIMITERS)).delimiter
    except csv.Error:
        pass
    counts = {d: sample.count(d) for d in DELIMITERS}
    return max(counts, key=counts.get) if any(counts.values()) else ","


def read_rows(content: bytes) -> list[list[str]]:
    if not content:
        raise ExtractionError("O arquivo CSV está vazio.")

    try:
        text = decode_text(content)
    except ExtractionError:
        raise ExtractionError("Codificação do CSV inválida.")

    delimiter = _detect_delimiter(text)
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def parse(content: bytes, source: str | None = None) -> ExtractionResult:
    rows = read_rows(content)

    if not rows or not any(cell.strip() for cell in rows[0]):
        raise ExtractionError("Cabeçalho do CSV não encontrado.")

    transactions = find_header_and_parse(rows)

    return ExtractionResult(
        parser=PARSER,
        document_type="bank_statement" if source == "bank" else "accounting_ledger",
        transactions=transactions,
        confidence=None,
    )
