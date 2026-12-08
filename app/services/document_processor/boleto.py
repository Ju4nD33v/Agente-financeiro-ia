"""Linha digitavel / codigo de barras de boletos (FEBRABAN)."""

import re
from datetime import date, timedelta
from decimal import Decimal


BASE_1997 = date(1997, 10, 7)
# O fator de vencimento chegou a 9999 em 21/02/2025 e reiniciou em 1000.
BASE_2025 = date(2025, 2, 22)


def find_digitable_line(text: str) -> str | None:
    """Linha digitavel de boleto bancario (47) ou de arrecadacao (48)."""

    candidates = re.findall(r"(?<![\d])(?:\d[\d. ]{44,60}\d)(?![\d])", text or "")
    for candidate in candidates:
        digits = re.sub(r"\D", "", candidate)
        if len(digits) in (47, 48):
            return digits
    return None


def _due_date_from_factor(factor: int, reference: date) -> date | None:
    if factor == 0:
        return None
    old_cycle = BASE_1997 + timedelta(days=factor)
    candidates = [old_cycle]
    if factor >= 1000:
        candidates.append(BASE_2025 + timedelta(days=factor - 1000))
    return min(candidates, key=lambda d: abs((d - reference).days))


def decode(line: str, reference: date | None = None) -> dict:
    """
    Dados do boleto a partir da linha digitavel.

    Bancario (47 digitos): banco, vencimento (fator) e valor.
    Arrecadacao/convenio (48 digitos, comeca com 8): valor quando o
    identificador de valor efetivo for 6 ou 8.
    """

    reference = reference or date.today()
    digits = re.sub(r"\D", "", line or "")
    data: dict = {"digitable_line": digits}

    if len(digits) == 47:
        data["kind"] = "bank_slip"
        data["bank_code"] = digits[:3]
        factor = int(digits[33:37])
        cents = int(digits[37:47])
        due = _due_date_from_factor(factor, reference)
        if due:
            data["due_date"] = due.isoformat()
        if cents:
            data["amount"] = str(Decimal(cents) / 100)
    elif len(digits) == 48 and digits[0] == "8":
        data["kind"] = "collection_slip"
        # Remove os digitos verificadores de cada bloco (12 = 11 + DV).
        barcode = "".join(digits[i:i + 11] for i in range(0, 48, 12))
        if barcode[2] in "68":
            cents = int(barcode[4:15])
            if cents:
                data["amount"] = str(Decimal(cents) / 100)
    return data
