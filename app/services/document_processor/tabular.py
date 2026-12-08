"""
Interpretacao de planilhas (CSV, XLSX, XLS) com cabecalhos variados.

Reconhece os nomes de coluna mais comuns em extratos e relatorios
contabeis brasileiros e aceita:
- uma coluna de valor com sinal (ou com sufixo D/C), ou
- colunas separadas de debito e credito, ou
- uma coluna de valor + uma coluna de tipo (D/C, debito/credito).
"""

from app.services.document_processor.common import (
    ExtractionError,
    ParsedTransaction,
    clean_text,
    find_counterparty_document,
    normalize_document_number,
    normalize_header,
    parse_amount,
    parse_date,
)


ALIASES = {
    "date": {
        "data", "date", "dt", "data_lancamento", "data_movimento", "data_mov",
        "data_transacao", "data_pagamento", "dt_lancamento", "data_operacao",
        "data_contabil", "vencimento_pagamento",
    },
    "description": {
        "descricao", "description", "historico", "memo", "lancamento",
        "descricao_lancamento", "detalhe", "detalhes", "complemento", "titulo",
    },
    "amount": {"valor", "amount", "valor_r", "valor_rs", "montante", "vlr", "valor_lancamento"},
    "debit": {"debito", "debit", "saida", "saidas", "valor_debito", "debitos"},
    "credit": {"credito", "credit", "entrada", "entradas", "valor_credito", "creditos"},
    "kind": {"tipo", "type", "d_c", "dc", "natureza", "sinal", "tipo_lancamento"},
    "counterparty": {
        "favorecido", "beneficiario", "fornecedor", "cliente", "contraparte",
        "pagador", "recebedor", "nome", "razao_social", "participante",
    },
    "document": {"cpf_cnpj", "cnpj", "cpf", "documento_favorecido", "cnpj_cpf", "doc_favorecido"},
    "external_id": {"id", "identificador", "fitid", "documento", "num_documento", "n_documento", "numero_documento", "nr_documento"},
}

REQUIRED_MESSAGE = (
    "O arquivo precisa conter as colunas: data, descricao e valor "
    "(ou colunas de débito e crédito)."
)


def map_header(header: list) -> dict[str, int]:
    normalized = [normalize_header(h) for h in header]

    if len([h for h in normalized if h]) != len(set(h for h in normalized if h)):
        raise ExtractionError("O arquivo possui colunas duplicadas.")

    mapping: dict[str, int] = {}
    for index, name in enumerate(normalized):
        if not name:
            continue
        for key, options in ALIASES.items():
            if key not in mapping and name in options:
                mapping[key] = index
                break

    return mapping


def is_header(row: list) -> bool:
    mapping = map_header_safe(row)
    has_amount = "amount" in mapping or ("debit" in mapping or "credit" in mapping)
    return "date" in mapping and "description" in mapping and has_amount


def map_header_safe(row: list) -> dict[str, int]:
    try:
        return map_header(row)
    except ExtractionError:
        return {}


def _cell(row: list, index: int | None):
    if index is None or index >= len(row):
        return None
    value = row[index]
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _signed_amount(row, mapping) -> object:
    if "amount" in mapping:
        raw = _cell(row, mapping["amount"])
        if raw is None:
            return None
        amount = parse_amount(raw)
        kind = _cell(row, mapping.get("kind"))
        if kind is not None:
            kind_norm = normalize_header(str(kind))
            if kind_norm in {"d", "debito", "debit", "saida", "dr"} and amount > 0:
                amount = -amount
            elif kind_norm in {"c", "credito", "credit", "entrada", "cr"} and amount < 0:
                amount = -amount
        return amount

    debit = _cell(row, mapping.get("debit"))
    credit = _cell(row, mapping.get("credit"))

    debit_value = parse_amount(debit) if debit is not None else None
    credit_value = parse_amount(credit) if credit is not None else None

    if debit_value and credit_value:
        raise ValueError("débito e crédito preenchidos na mesma linha")
    if debit_value:
        return -abs(debit_value)
    if credit_value:
        return abs(credit_value)
    if debit_value is not None or credit_value is not None:
        return parse_amount("0")
    return None


def rows_to_transactions(rows: list[list], header_row_number: int = 1) -> list[ParsedTransaction]:
    """
    `rows[0]` e o cabecalho. `header_row_number` e a linha (1-based) do
    cabecalho no arquivo original, para mensagens de erro corretas.
    """

    if not rows:
        raise ExtractionError("Cabeçalho do arquivo não encontrado.")

    mapping = map_header(rows[0])

    has_amount = "amount" in mapping or "debit" in mapping or "credit" in mapping
    if "date" not in mapping or "description" not in mapping or not has_amount:
        raise ExtractionError(REQUIRED_MESSAGE)

    width = len(rows[0])
    transactions: list[ParsedTransaction] = []

    for offset, row in enumerate(rows[1:], start=1):
        row_number = header_row_number + offset
        row = list(row)

        if not any(str(v).strip() for v in row if v is not None):
            continue

        if len(row) > width and any(str(v).strip() for v in row[width:] if v is not None):
            raise ExtractionError(f"Linha {row_number}: quantidade de colunas inválida.")

        raw_date = _cell(row, mapping["date"])
        description = _cell(row, mapping["description"])

        # Linhas de saldo/total sem valor sao ignoradas.
        if description and normalize_header(str(description)).startswith(
            ("saldo", "total", "s_a_l_d_o")
        ):
            continue

        try:
            amount = _signed_amount(row, mapping)
        except ValueError:
            raise ExtractionError(f"Linha {row_number}: valor financeiro inválido.")

        if raw_date is None or not description or amount is None:
            raise ExtractionError(
                f"Linha {row_number}: existem campos obrigatórios vazios."
            )

        description = clean_text(description, 10_000)
        if len(description) > 500:
            raise ExtractionError(f"Linha {row_number}: descrição excede 500 caracteres.")

        try:
            transaction_date = parse_date(raw_date)
        except ValueError:
            raise ExtractionError(
                f"Linha {row_number}: data inválida. Utilize AAAA-MM-DD ou DD/MM/AAAA."
            )

        counterparty = _cell(row, mapping.get("counterparty"))
        document_number = normalize_document_number(_cell(row, mapping.get("document")))
        external_id = _cell(row, mapping.get("external_id"))

        transactions.append(
            ParsedTransaction(
                transaction_date=transaction_date,
                description=description,
                amount=amount,
                row_number=row_number,
                counterparty_name=clean_text(counterparty, 200) if counterparty else None,
                counterparty_document=document_number or find_counterparty_document(description),
                external_id=clean_text(external_id, 100) if external_id is not None else None,
                transaction_type="credit" if amount > 0 else "debit",
            )
        )

    if not transactions:
        raise ExtractionError("Nenhuma transação válida encontrada no arquivo.")

    return transactions


def find_header_and_parse(rows: list[list], max_scan: int = 30) -> list[ParsedTransaction]:
    """Planilhas costumam ter titulo/logotipo antes do cabecalho."""

    for index, row in enumerate(rows[:max_scan]):
        if is_header(row):
            return rows_to_transactions(rows[index:], header_row_number=index + 1)

    raise ExtractionError(REQUIRED_MESSAGE)
