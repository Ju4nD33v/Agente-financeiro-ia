
import unittest
from datetime import date
from decimal import Decimal

from app.services.reconciliation_rules import (
    normalize_description,
    description_similarity,
    classify_transaction_pair,
)


class TestReconciliationRules(unittest.TestCase):

    def test_normalize_description(self):
        result = normalize_description("TARIFA BANCÁRIA!!!")
        self.assertEqual(result, "tarifa bancaria")

    def test_description_similarity(self):
        similarity = description_similarity(
            "Recebimento de Cliente Alfa",
            "Recebimento Cliente Alfa",
        )
        self.assertGreaterEqual(similarity, 0.80)

    def test_exact_match(self):
        result = classify_transaction_pair(
            date(2026, 11, 1),
            "Recebimento de Cliente Alfa",
            Decimal("1500.00"),
            date(2026, 11, 1),
            "PIX RECEBIDO CLIENTE ALFA",
            Decimal("1500.00"),
        )
        self.assertEqual(result, "exact")

    def test_probable_match(self):
        result = classify_transaction_pair(
            date(2026, 11, 1),
            "Recebimento de Cliente Alfa",
            Decimal("1500.00"),
            date(2026, 11, 2),
            "Recebimento de Cliente Alfa",
            Decimal("1500.00"),
        )
        self.assertEqual(result, "probable")

    def test_divergent_match(self):
        result = classify_transaction_pair(
            date(2026, 11, 1),
            "Pagamento fornecedor Beta",
            Decimal("-420.50"),
            date(2026, 11, 1),
            "Pagamento fornecedor Beta",
            Decimal("-425.50"),
        )
        self.assertEqual(result, "divergent")

    def test_unmatched_transaction(self):
        result = classify_transaction_pair(
            date(2026, 11, 1),
            "Recebimento Cliente Alfa",
            Decimal("1500.00"),
            date(2026, 11, 10),
            "Pagamento fornecedor Beta",
            Decimal("-420.50"),
        )
        self.assertEqual(result, "unmatched")

    def test_different_signs_are_not_exact(self):
        result = classify_transaction_pair(
            date(2026, 11, 1),
            "Pagamento fornecedor Beta",
            Decimal("-420.50"),
            date(2026, 11, 1),
            "Pagamento fornecedor Beta",
            Decimal("420.50"),
        )
        self.assertEqual(result, "divergent")


if __name__ == "__main__":
    unittest.main()
