"""
Regras de comparacao entre duas transacoes.

Similaridade de descricoes (P8): extratos e lancamentos contabeis
descrevem o mesmo pagamento de formas diferentes
("PIX ENVIADO JOAO DA SILVA" x "Pagamento fornecedor Joao da Silva").
A similaridade e o maior valor entre:
- a semelhanca de caracteres (SequenceMatcher), e
- a sobreposicao de palavras significativas (sem termos bancarios
  genericos como PIX, TED, pagamento, fornecedor, LTDA).

Quando as duas transacoes trazem CPF/CNPJ da contraparte, o documento
decide: iguais = mesma contraparte; diferentes = contrapartes distintas.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher


DESCRIPTION_SIMILARITY_THRESHOLD = 0.80
# Compensacoes em fim de semana/feriado: ate 3 dias corridos.
MAX_DATE_DIFFERENCE_DAYS = 3

# Palavras que aparecem em qualquer lancamento e nao identificam nada.
STOPWORDS = {
    "pix", "ted", "doc", "tef", "transf", "transferencia", "transferencias",
    "enviado", "enviada", "recebido", "recebida", "receb", "recebimento",
    "pagamento", "pagto", "pgto", "pag", "pagamentos", "fornecedor",
    "fornecedores", "cliente", "clientes", "nf", "nfe", "nota", "fiscal",
    "ltda", "eireli", "me", "epp", "sa", "s", "a", "da", "de", "do", "das",
    "dos", "e", "em", "para", "por", "com", "ref", "referente", "deb",
    "debito", "cred", "credito", "conta", "cc", "banco", "bco", "ag",
    "agencia", "boleto", "tit", "titulo", "compra", "venda", "servico",
    "servicos", "valor", "lancamento", "online", "internet", "app", "cod",
    "codigo", "aut", "autom", "automatico", "n", "no", "num", "numero",
}


def normalize_description(description: str) -> str:
    """
    Normaliza uma descrição para comparação textual.
    Remove acentos, pontuação e diferenças entre maiúsculas/minúsculas.
    """
    normalized = unicodedata.normalize("NFKD", description or "")
    normalized = "".join(
        char for char in normalized
        if not unicodedata.combining(char)
    )

    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized)

    return normalized.strip()


def significant_tokens(description: str) -> set[str]:
    return {
        token
        for token in normalize_description(description).split()
        if len(token) >= 3 and not token.isdigit() and token not in STOPWORDS
    }


def token_similarity(first: str, second: str) -> float:
    a = significant_tokens(first)
    b = significant_tokens(second)
    if not a or not b:
        return 0.0
    common = len(a & b)
    if common == 0:
        return 0.0
    # Uma unica palavra em comum so vale se for o nome inteiro de um lado.
    overlap = common / min(len(a), len(b))
    if common == 1 and min(len(a), len(b)) > 1:
        overlap *= 0.75
    return overlap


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

    sequence = SequenceMatcher(
        None,
        first_normalized,
        second_normalized,
    ).ratio()

    return max(sequence, token_similarity(first, second))


def party_similarity(
    first_description: str,
    second_description: str,
    first_document: str | None = None,
    second_document: str | None = None,
) -> float:
    """Similaridade considerando o CPF/CNPJ da contraparte, se existir."""

    if first_document and second_document:
        if first_document == second_document:
            return 1.0
        # Mesma raiz de CNPJ (matriz/filial).
        if len(first_document) == len(second_document) == 14 and first_document[:8] == second_document[:8]:
            return 0.95
        return min(0.5, description_similarity(first_description, second_description))

    return description_similarity(first_description, second_description)


def classify_transaction_pair(
    first_date: date,
    first_description: str,
    first_amount: Decimal,
    second_date: date,
    second_description: str,
    second_amount: Decimal,
    first_document: str | None = None,
    second_document: str | None = None,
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

    similarity = party_similarity(
        first_description,
        second_description,
        first_document,
        second_document,
    )

    # Correspondência exata: mesma data e mesmo valor.
    if first_date == second_date and first_amount == second_amount:
        return "exact"

    # Correspondência provável: mesmo valor, poucos dias de diferença
    # e contraparte/descrição compatível.
    if (
        first_amount == second_amount
        and date_difference <= MAX_DATE_DIFFERENCE_DAYS
        and similarity >= DESCRIPTION_SIMILARITY_THRESHOLD
    ):
        return "probable"

    # Divergência: mesma data, descrição semelhante e valor diferente.
    if (
        first_date == second_date
        and first_amount != second_amount
        and similarity >= DESCRIPTION_SIMILARITY_THRESHOLD
    ):
        return "divergent"

    return "unmatched"


def pair_confidence(
    status: str,
    similarity: float,
    date_difference: int,
    amount_difference: Decimal = Decimal("0"),
    reference_amount: Decimal = Decimal("1"),
) -> Decimal:
    """
    Confianca composta (P10), de 0 a 100:
    - exato: 100 com descricao compativel; 85-99 conforme a descricao;
    - provavel: base 70 + descricao - dias de diferenca;
    - divergente: descricao - proporcao da diferenca de valor.
    """

    if status == "exact":
        value = 100 if similarity >= 0.5 else 85 + similarity * 28
    elif status == "probable":
        value = 70 + similarity * 30 - date_difference * 4
    else:
        ratio = float(abs(amount_difference) / max(abs(reference_amount), Decimal("0.01")))
        value = similarity * 100 - min(ratio, 1) * 50

    value = max(0, min(100, value))
    return Decimal(str(round(value, 2))).quantize(Decimal("0.01"))
