import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import SecretStr

from app.config import get_settings
from uuid import uuid4
from datetime import date

from app.models import MatchStatus
from app.services.ai_reconciliation import AIReconciliationError
from app.services.reconciliation_engine import (
    _classify_exact_group,
    _apply_ai_suggestions,
)
class TestExactGroupClassification(unittest.TestCase):

    def test_one_transaction_on_each_side_is_exact(self):
        self.assertEqual(_classify_exact_group(1, 1), "exact")

    def test_multiple_bank_transactions_are_duplicate_when_accounting_exists(self):
        self.assertEqual(_classify_exact_group(2, 1), "duplicate")

    def test_multiple_accounting_transactions_are_duplicate_when_bank_exists(self):
        self.assertEqual(_classify_exact_group(1, 2), "duplicate")

    def test_multiple_bank_transactions_without_accounting_are_not_duplicate(self):
        self.assertIsNone(_classify_exact_group(2, 0))

    def test_multiple_accounting_transactions_without_bank_are_not_duplicate(self):
        self.assertIsNone(_classify_exact_group(0, 2))

    def test_empty_group_is_not_duplicate(self):
        self.assertIsNone(_classify_exact_group(0, 0))


class TestAIReconciliationIntegration(unittest.TestCase):

    def setUp(self):
        self.bank_id = uuid4()
        self.accounting_id = uuid4()
        self.reconciliation_id = uuid4()

        self.bank_transaction = SimpleNamespace(
            id=self.bank_id,
            transaction_date=date(2026, 1, 15),
            amount=100,
            description="Pagamento fornecedor",
        )

        self.accounting_transaction = SimpleNamespace(
            id=self.accounting_id,
            transaction_date=date(2026, 1, 15),
            amount=100,
            description="Pagamento fornecedor",
        )
        self.bank_remaining = {
            self.bank_id: self.bank_transaction
        }

        self.accounting_remaining = {
            self.accounting_id: self.accounting_transaction
        }

    @patch.multiple(get_settings(), ai_reconciliation_enabled=False)
    @patch("app.services.reconciliation_engine.request_ai_suggestions")
    def test_disabled_ai_does_not_call_api(self, mock_request):
        result = _apply_ai_suggestions(
            db=None,
            reconciliation_id=self.reconciliation_id,
            bank_remaining=self.bank_remaining,
            accounting_remaining=self.accounting_remaining,
        )

        self.assertEqual(result, 0)
        mock_request.assert_not_called()

    @patch.multiple(
        get_settings(),
        ai_reconciliation_enabled=True,
        openai_api_key=SecretStr("test-key"),
        openai_model="test-model",
    )
    @patch("app.services.reconciliation_engine._save_match")
    @patch("app.services.reconciliation_engine.request_ai_suggestions")
    @patch("app.services.reconciliation_engine.build_ai_reconciliation_payload")
    def test_valid_suggestion_is_saved_and_removed_from_remaining(
        self,
        mock_payload,
        mock_request,
        mock_save,
    ):
        mock_request.return_value = [
            {
                "bank_transaction_id": self.bank_id,
                "accounting_transaction_id": self.accounting_id,
                "confidence": 95,
                "explanation": "Valores e descrições compatíveis.",
            }
        ]

        result = _apply_ai_suggestions(
            db=None,
            reconciliation_id=self.reconciliation_id,
            bank_remaining=self.bank_remaining,
            accounting_remaining=self.accounting_remaining,
        )

        self.assertEqual(result, 1)
        self.assertEqual(self.bank_remaining, {})
        self.assertEqual(self.accounting_remaining, {})

        mock_save.assert_called_once()

        saved_match = mock_save.call_args.kwargs

        self.assertEqual(saved_match["status"], MatchStatus.suggested)
        self.assertEqual(saved_match["rule"], "ai_suggestion")
        self.assertEqual(saved_match["confidence"], 95)

    @patch.multiple(
        get_settings(),
        ai_reconciliation_enabled=True,
        openai_api_key=SecretStr("test-key"),
        openai_model="test-model",
    )
    @patch("app.services.reconciliation_engine._save_match")
    @patch(
        "app.services.reconciliation_engine.request_ai_suggestions",
        side_effect=AIReconciliationError("Erro simulado"),
    )
    def test_ai_error_does_not_interrupt_reconciliation(
        self,
        mock_request,
        mock_save,
    ):
        result = _apply_ai_suggestions(
            db=None,
            reconciliation_id=self.reconciliation_id,
            bank_remaining=self.bank_remaining,
            accounting_remaining=self.accounting_remaining,
        )

        self.assertEqual(result, 0)
        self.assertIn(self.bank_id, self.bank_remaining)
        self.assertIn(self.accounting_id, self.accounting_remaining)
        mock_save.assert_not_called()

if __name__ == "__main__":
    unittest.main()
