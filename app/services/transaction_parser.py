
import csv
import io

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


@dataclass
class ParsedTransaction:
    transaction_date: date
    description: str
    amount: Decimal
    row_number: int


def decode_csv(content: bytes) -> str:

    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue

    raise ValueError("Codificação do CSV inválida.")


def parse_csv_transactions(content: bytes) -> list[ParsedTransaction]:

    if not content:
        raise ValueError("O arquivo CSV está vazio.")

    text = decode_csv(content)

    reader = csv.DictReader(io.StringIO(text))

    if not reader.fieldnames:
        raise ValueError("Cabeçalho do CSV não encontrado.")

    reader.fieldnames = [
        field.strip().lower()
        for field in reader.fieldnames
        if field is not None
    ]

    required_columns = {"data", "descricao", "valor"}

    if not required_columns.issubset(set(reader.fieldnames)):
        raise ValueError(
            "O CSV precisa conter as colunas: data, descricao e valor."
        )

    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("O CSV possui colunas duplicadas.")

    transactions = []

    for row_number, row in enumerate(reader, start=2):

        if not any(str(value or "").strip() for value in row.values()):
            continue

        if None in row or any(
            row.get(column) is None
            for column in required_columns
        ):
            raise ValueError(
                f"Linha {row_number}: quantidade de colunas inválida."
            )

        raw_date = row["data"].strip()
        description = row["descricao"].strip()
        raw_amount = row["valor"].strip()

        if not raw_date or not description or not raw_amount:
            raise ValueError(
                f"Linha {row_number}: existem campos obrigatórios vazios."
            )

        if len(description) > 500:
            raise ValueError(
                f"Linha {row_number}: descrição excede 500 caracteres."
            )

        try:
            transaction_date = date.fromisoformat(raw_date)
        except ValueError:
            raise ValueError(
                f"Linha {row_number}: data inválida. Utilize YYYY-MM-DD."
            )

        try:
            amount = Decimal(raw_amount)

            if not amount.is_finite():
                raise ValueError()

            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError()

            if abs(amount) >= Decimal("10000000000000"):
                raise ValueError()

        except (InvalidOperation, ValueError):
            raise ValueError(
                f"Linha {row_number}: valor financeiro inválido."
            )

        transactions.append(
            ParsedTransaction(
                transaction_date=transaction_date,
                description=description,
                amount=amount,
                row_number=row_number
            )
        )

    if not transactions:
        raise ValueError("Nenhuma transação válida encontrada no CSV.")

    return transactions
