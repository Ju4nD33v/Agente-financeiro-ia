
import re
import unicodedata
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher


DESCRIPTION_SIMILARITY_THRESHOLD = 0.80
MAX_DATE_DIFFERENCE_DAYS = 1


def normalize_description(description: str) -> str:
    """
    Normaliza uma descrição para comparação textual.
    Remove acentos, pontuação e diferenças entre maiúsculas/minúsculas.
    """
    normalized = unicodedata.normalize("NFKD", description)
    normalized = "".join(
        char for char in normalized
        if not unicodedata.combining(char)
    )

    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized)

    return normalized.strip()


def description_similarity(
    first: str,
    second: str,
) -> float:
    """
    Retorna a similaridade entre duas descrições, de 0 a 1.
    """
    first_normalized = normalize_description(first)
    second_normalized = normalize_description(second)

    if not first_normalized or not second_normalized:
        return 0.0

    return SequenceMatcher(
        None,
        first_normalized,
        second_normalized,
    ).ratio()


def classify_transaction_pair(
    first_date: date,
    first_description: str,
    first_amount: Decimal,
    second_date: date,
    second_description: str,
    second_amount: Decimal,
) -> str:
    """
    Classifica um possível par de transações.

    A função avalia somente um par.
    A identificação de duplicidades e ambiguidades
    será responsabilidade do motor de conciliação.
    """

    first_amount = Decimal(first_amount)
    second_amount = Decimal(second_amount)

    date_difference = abs((first_date - second_date).days)

    similarity = description_similarity(
        first_description,
        second_description,
    )

    # Correspondência exata: preserva a regra atual.
    if first_date == second_date and first_amount == second_amount:
        return "exact"

    # Correspondência provável:
    # mesmo valor, até um dia de diferença
    # e descrição suficientemente semelhante.
    if (
        first_amount == second_amount
        and date_difference <= MAX_DATE_DIFFERENCE_DAYS
        and similarity >= DESCRIPTION_SIMILARITY_THRESHOLD
    ):
        return "probable"

    # Divergência:
    # mesma data, descrição semelhante e valor diferente.
    if (
        first_date == second_date
        and first_amount != second_amount
        and similarity >= DESCRIPTION_SIMILARITY_THRESHOLD
    ):
        return "divergent"

    return "unmatched"
