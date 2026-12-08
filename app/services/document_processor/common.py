"""
Estruturas e funcoes compartilhadas pelos parsers de documentos.

Todo parser devolve um `ExtractionResult` padronizado; nenhum parser
grava no banco. Quem persiste e `service.py`.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


MAX_ABS_AMOUNT = Decimal("10000000000000")


class ExtractionError(ValueError):
    """Falha esperada de extracao, com mensagem segura para o usuario."""


@dataclass
class ParsedTransaction:
    transaction_date: date
    description: str
    amount: Decimal
    row_number: int
    counterparty_name: str | None = None
    counterparty_document: str | None = None
    external_id: str | None = None
    transaction_type: str | None = None


@dataclass
class FiscalInstallment:
    number: str | None
    due_date: date | None
    amount: Decimal


@dataclass
class ParsedFiscalDocument:
    model: str                       # nfe | nfce | nfse
    access_key: str | None
    number: str | None
    series: str | None
    issue_date: date | None
    issuer_document: str | None
    issuer_name: str | None
    recipient_document: str | None
    recipient_name: str | None
    total_amount: Decimal
    taxes: dict[str, Decimal] = field(default_factory=dict)
    installments: list[FiscalInstallment] = field(default_factory=list)
    description: str | None = None


@dataclass
class ExtractionResult:
    """
    Resultado padronizado de um documento.

    - document_type: bank_statement, accounting_ledger, nfe, nfse, boleto,
      payment_receipt, spreadsheet, unknown.
    - needs_review: dados extraidos sem confianca suficiente (OCR, IA,
      campos ausentes). O usuario confirma antes de virar registro.
    - issues: problemas encontrados (campos ausentes, ilegivel...).
    - fields: dados estruturados (valores, datas, CNPJ/CPF, linha
      digitavel...), guardados em documents.extracted_data.
    """

    parser: str
    document_type: str
    transactions: list[ParsedTransaction] = field(default_factory=list)
    fiscal_documents: list[ParsedFiscalDocument] = field(default_factory=list)
    fields: dict = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    needs_review: bool = False
    confidence: Decimal | None = None
    account_info: dict = field(default_factory=dict)


# ---------------------------------------------------------------- texto

def decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("Codificação de texto inválida.")


def normalize_header(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_")


def clean_text(value, limit: int = 500) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


# ---------------------------------------------------------------- datas

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%Y/%m/%d",
    "%Y%m%d",
)


def parse_date(value) -> date:
    """Aceita ISO, dd/mm/aaaa, dd/mm/aa, dd-mm-aaaa, aaaammdd e datetime."""

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    raw = str(value or "").strip()

    # Remove horario: "2026-11-01T10:00:00-03:00" / "01/11/2026 10:00".
    raw = re.split(r"[T\s]", raw, maxsplit=1)[0]

    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
        if 1900 <= parsed.year <= 2200:
            return parsed

    raise ValueError(f"data inválida: {value!r}")


# ---------------------------------------------------------------- valores

def parse_amount(value) -> Decimal:
    """
    Converte valores financeiros em formatos brasileiros e internacionais:
    1234.56 · -1234,56 · 1.234,56 · 1,234.56 · R$ 1.234,56 · (123,45)
    · 123,45 D · 123,45- · +1.000,00 C
    """

    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        amount = Decimal(str(value))
    else:
        raw = str(value or "").strip().upper()

        if not raw:
            raise ValueError("valor vazio")

        negative = False

        if raw.startswith("(") and raw.endswith(")"):
            negative = True
            raw = raw[1:-1]

        if re.search(r"\s*D$", raw):
            negative = True
            raw = re.sub(r"\s*D$", "", raw)
        elif re.search(r"\s*C$", raw):
            raw = re.sub(r"\s*C$", "", raw)

        raw = raw.replace("R$", "").replace(" ", "").replace(" ", "")

        if raw.endswith("-"):
            negative = True
            raw = raw[:-1]

        if raw.startswith("-"):
            negative = not negative if raw.count("-") == 1 else negative
            raw = raw[1:]
        elif raw.startswith("+"):
            raw = raw[1:]

        if not re.fullmatch(r"[0-9.,]+", raw):
            raise ValueError(f"valor inválido: {value!r}")

        last_comma = raw.rfind(",")
        last_dot = raw.rfind(".")

        if last_comma > last_dot:
            # Decimal com virgula: 1.234,56
            raw = raw.replace(".", "").replace(",", ".")
        elif last_dot > last_comma and last_comma != -1:
            # Decimal com ponto e milhar com virgula: 1,234.56
            raw = raw.replace(",", "")
        elif last_dot != -1 and raw.count(".") > 1:
            # So pontos de milhar: 1.234.567
            raw = raw.replace(".", "")

        try:
            amount = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"valor inválido: {value!r}")

        if negative:
            amount = -amount

    if not amount.is_finite():
        raise ValueError("valor inválido")

    if amount != amount.quantize(Decimal("0.01")):
        raise ValueError("valor com mais de duas casas decimais")

    if abs(amount) >= MAX_ABS_AMOUNT:
        raise ValueError("valor fora dos limites")

    return amount.quantize(Decimal("0.01"))


# ---------------------------------------------------------------- CPF/CNPJ

def _cnpj_digit(base: str, weights: list[int]) -> str:
    total = sum((ord(c) - 48) * w for c, w in zip(base, weights))
    remainder = total % 11
    return "0" if remainder < 2 else str(11 - remainder)


def is_valid_cnpj(value: str) -> bool:
    if not re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", value or ""):
        return False
    if len(set(value)) == 1:
        return False
    first = _cnpj_digit(value[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = _cnpj_digit(value[:12] + first, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return value[-2:] == first + second


def is_valid_cpf(value: str) -> bool:
    if not re.fullmatch(r"\d{11}", value or "") or len(set(value)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(value[i]) * (size + 1 - i) for i in range(size))
        digit = (total * 10) % 11 % 10
        if digit != int(value[size]):
            return False
    return True


def normalize_document_number(value) -> str | None:
    """CPF/CNPJ sem pontuacao, ou None se invalido."""

    if value is None:
        return None
    raw = re.sub(r"[.\-/\s]", "", str(value)).upper()
    if len(raw) == 14 and is_valid_cnpj(raw):
        return raw
    if len(raw) == 11 and is_valid_cpf(raw):
        return raw
    return None


_CNPJ_PATTERN = re.compile(r"\b[A-Z0-9]{2}\.?[A-Z0-9]{3}\.?[A-Z0-9]{3}/?[A-Z0-9]{4}-?\d{2}\b")
_CPF_PATTERN = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")


def find_documents(text: str) -> dict[str, list[str]]:
    """CNPJs e CPFs validos encontrados num texto (sem repeticao)."""

    upper = (text or "").upper()
    cnpjs: list[str] = []
    cpfs: list[str] = []

    for match in _CNPJ_PATTERN.findall(upper):
        number = re.sub(r"[.\-/]", "", match)
        if len(number) == 14 and is_valid_cnpj(number) and number not in cnpjs:
            cnpjs.append(number)

    for match in _CPF_PATTERN.findall(upper):
        number = re.sub(r"[.\-]", "", match)
        if is_valid_cpf(number) and number not in cpfs:
            cpfs.append(number)

    return {"cnpjs": cnpjs, "cpfs": cpfs}


def find_counterparty_document(text: str) -> str | None:
    found = find_documents(text)
    return (found["cnpjs"] or found["cpfs"] or [None])[0]
