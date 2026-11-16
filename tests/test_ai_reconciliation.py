import httpx
import json

from app.services.ai_reconciliation import (
    parse_ai_response,
    request_ai_suggestions,
    validate_ai_financial_consistency,
)

import unittest
from uuid import uuid4
from decimal import Decimal

from datetime import date
from types import SimpleNamespace

from app.services.ai_reconciliation import (
    AI_RESPONSE_SCHEMA,
    build_ai_prompt,
)

from app.services.ai_reconciliation import (
    build_ai_reconciliation_payload,
)

from app.services.ai_reconciliation import (
    AIReconciliationError,
    validate_ai_suggestions,
)


class TestAIReconciliation(unittest.TestCase):

    def setUp(self):
        self.bank_id = uuid4()
        self.accounting_id = uuid4()

        self.bank_ids = {self.bank_id}
        self.accounting_ids = {self.accounting_id}

        self.valid_suggestion = {
            "bank_transaction_id": str(self.bank_id),
            "accounting_transaction_id": str(self.accounting_id),
            "confidence": 95,
            "explanation": "Valor e fornecedor compatíveis.",
        }

    def test_valid_suggestion(self):
        result = validate_ai_suggestions(
            [self.valid_suggestion],
            self.bank_ids,
            self.accounting_ids,
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["confidence"], Decimal("95.00"))

    def test_unknown_bank_transaction(self):
        suggestion = self.valid_suggestion.copy()
        suggestion["bank_transaction_id"] = str(uuid4())

        with self.assertRaises(AIReconciliationError):
            validate_ai_suggestions(
                [suggestion],
                self.bank_ids,
                self.accounting_ids,
            )

    def test_unknown_accounting_transaction(self):
        suggestion = self.valid_suggestion.copy()
        suggestion["accounting_transaction_id"] = str(uuid4())

        with self.assertRaises(AIReconciliationError):
            validate_ai_suggestions(
                [suggestion],
                self.bank_ids,
                self.accounting_ids,
            )

    def test_confidence_out_of_range(self):
        suggestion = self.valid_suggestion.copy()
        suggestion["confidence"] = 150

        with self.assertRaises(AIReconciliationError):
            validate_ai_suggestions(
                [suggestion],
                self.bank_ids,
                self.accounting_ids,
            )

    def test_duplicate_transaction_association(self):
        suggestions = [
            self.valid_suggestion,
            self.valid_suggestion,
        ]

        with self.assertRaises(AIReconciliationError):
            validate_ai_suggestions(
                suggestions,
                self.bank_ids,
                self.accounting_ids,
            )

    def test_empty_explanation(self):
        suggestion = self.valid_suggestion.copy()
        suggestion["explanation"] = ""

        with self.assertRaises(AIReconciliationError):
            validate_ai_suggestions(
                [suggestion],
                self.bank_ids,
                self.accounting_ids,
            )


if __name__ == "__main__":
    unittest.main()


class TestAIReconciliationPayload(unittest.TestCase):

    def test_build_payload(self):
        bank_id = uuid4()
        accounting_id = uuid4()

        bank_transaction = SimpleNamespace(
            id=bank_id,
            transaction_date=date(2026, 11, 10),
            description="PIX FORNECEDOR ABC",
            amount=Decimal("-1500.00"),
        )

        accounting_transaction = SimpleNamespace(
            id=accounting_id,
            transaction_date=date(2026, 11, 10),
            description="Pagamento fornecedor ABC",
            amount=Decimal("-1500.00"),
        )

        result = build_ai_reconciliation_payload(
            [bank_transaction],
            [accounting_transaction],
        )

        self.assertEqual(
            result["bank_transactions"][0]["id"],
            str(bank_id),
        )

        self.assertEqual(
            result["accounting_transactions"][0]["id"],
            str(accounting_id),
        )

        self.assertEqual(
            result["bank_transactions"][0]["amount"],
            "-1500.00",
        )

        self.assertEqual(
            result["bank_transactions"][0]["date"],
            "2026-11-10",
        )

class TestAIReconciliationContract(unittest.TestCase):

    def test_prompt_contains_transactions(self):
        payload = {
            "bank_transactions": [
                {
                    "id": "bank-123",
                    "date": "2026-11-10",
                    "description": "PIX FORNECEDOR ABC",
                    "amount": "-1500.00",
                }
            ],
            "accounting_transactions": [],
        }

        prompt = build_ai_prompt(payload)

        self.assertIn("bank-123", prompt)
        self.assertIn("PIX FORNECEDOR ABC", prompt)
        self.assertIn("conciliação financeira", prompt)

    def test_schema_requires_all_suggestion_fields(self):
        schema = AI_RESPONSE_SCHEMA["properties"]["suggestions"]
        item = schema["items"]

        self.assertEqual(
            set(item["required"]),
            {
                "bank_transaction_id",
                "accounting_transaction_id",
                "confidence",
                "explanation",
            },
        )

        self.assertFalse(item["additionalProperties"])

    def test_schema_allows_empty_suggestions(self):
        schema = AI_RESPONSE_SCHEMA["properties"]["suggestions"]

        self.assertEqual(schema["type"], "array")


class TestAIReconciliationHTTP(unittest.TestCase):

    def setUp(self):
        self.bank_id = uuid4()
        self.accounting_id = uuid4()

        self.bank_ids = {self.bank_id}
        self.accounting_ids = {self.accounting_id}
        self.bank_transactions = [
            SimpleNamespace(
                id=self.bank_id,
                transaction_date=date(2026, 11, 10),
                description="PIX FORNECEDOR ABC",
                amount=Decimal("-1500.00"),
            )
        ]

        self.accounting_transactions = [
            SimpleNamespace(
                id=self.accounting_id,
                transaction_date=date(2026, 11, 10),
                description="Pagamento fornecedor ABC",
                amount=Decimal("-1500.00"),
            )
        ]

        self.payload = {
            "bank_transactions": [
                {
                    "id": str(self.bank_id),
                    "date": "2026-11-10",
                    "description": "PIX FORNECEDOR ABC",
                    "amount": "-1500.00",
                }
            ],
            "accounting_transactions": [
                {
                    "id": str(self.accounting_id),
                    "date": "2026-11-10",
                    "description": "Pagamento fornecedor ABC",
                    "amount": "-1500.00",
                }
            ],
        }

        self.suggestion = {
            "bank_transaction_id": str(self.bank_id),
            "accounting_transaction_id": str(self.accounting_id),
            "confidence": 95,
            "explanation": "Valor e descrição compatíveis.",
        }

    def make_response(self, status_code=200):
        response_data = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps({
                                "suggestions": [self.suggestion]
                            }),
                        }
                    ],
                }
            ],
        }

        return httpx.Response(
            status_code,
            json=response_data,
        )

    def test_successful_api_simulation(self):
        def handler(request):
            self.assertEqual(
                request.headers["Authorization"],
                "Bearer test-key",
            )

            body = json.loads(request.content)

            self.assertEqual(body["model"], "test-model")
            self.assertEqual(
                body["text"]["format"]["type"],
                "json_schema",
            )
            self.assertTrue(
                body["text"]["format"]["strict"]
            )

            return self.make_response()

        transport = httpx.MockTransport(handler)

        with httpx.Client(transport=transport) as client:
            result = request_ai_suggestions(
                payload=self.payload,
                api_key="test-key",
                model="test-model",
                bank_transaction_ids=self.bank_ids,
                accounting_transaction_ids=self.accounting_ids,
                bank_transactions=self.bank_transactions,
                accounting_transactions=self.accounting_transactions,
                client=client,
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["bank_transaction_id"],
            self.bank_id,
        )

    def test_incomplete_response(self):
        response = {
            "status": "incomplete",
            "output": [],
        }

        with self.assertRaises(AIReconciliationError):
            parse_ai_response(response)

    def test_refusal_response(self):
        response = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "refusal",
                            "refusal": "Solicitação recusada.",
                        }
                    ],
                }
            ],
        }

        with self.assertRaises(AIReconciliationError):
            parse_ai_response(response)

    def test_invalid_json_response(self):
        response = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "resposta inválida",
                        }
                    ],
                }
            ],
        }

        with self.assertRaises(AIReconciliationError):
            parse_ai_response(response)

    def test_api_http_error(self):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                429,
                json={"error": {"message": "Quota exceeded"}},
            )
        )

        with httpx.Client(transport=transport) as client:
            with self.assertRaises(AIReconciliationError):
                request_ai_suggestions(
                    payload=self.payload,
                    api_key="test-key",
                    model="test-model",
                    bank_transaction_ids=self.bank_ids,
                    accounting_transaction_ids=self.accounting_ids,
                    bank_transactions=self.bank_transactions,
                    accounting_transactions=self.accounting_transactions,
                    client=client,
                )
    def test_invalid_response_structure(self):
        with self.assertRaises(AIReconciliationError):
            parse_ai_response([])

    def test_invalid_output_structure(self):
        response = {
            "status": "completed",
            "output": "estrutura inválida",
        }

        with self.assertRaises(AIReconciliationError):
            parse_ai_response(response)

class TestAIFinancialConsistency(unittest.TestCase):

    def setUp(self):
        from datetime import date
        from types import SimpleNamespace
        from uuid import uuid4

        self.bank = SimpleNamespace(
            id=uuid4(),
            transaction_date=date(2026, 11, 10),
            description="Pagamento fornecedor",
            amount=Decimal("-150.00"),
        )

        self.accounting = SimpleNamespace(
            id=uuid4(),
            transaction_date=date(2026, 11, 11),
            description="Pagamento fornecedor",
            amount=Decimal("-150.00"),
        )

        self.suggestion = {
            "bank_transaction_id": self.bank.id,
            "accounting_transaction_id": self.accounting.id,
            "confidence": Decimal("95.00"),
            "explanation": "Valores e sinais compatíveis.",
        }

    def test_valid_financial_match(self):
        result = validate_ai_financial_consistency(
            [self.suggestion],
            [self.bank],
            [self.accounting],
        )

        self.assertEqual(len(result), 1)

    def test_incompatible_signs(self):
        self.accounting.amount = Decimal("150.00")

        with self.assertRaises(AIReconciliationError):
            validate_ai_financial_consistency(
                [self.suggestion],
                [self.bank],
                [self.accounting],
            )

    def test_different_amounts(self):
        self.accounting.amount = Decimal("-200.00")

        with self.assertRaises(AIReconciliationError):
            validate_ai_financial_consistency(
                [self.suggestion],
                [self.bank],
                [self.accounting],
            )

    def test_unknown_transaction(self):
        self.suggestion["bank_transaction_id"] = uuid4()

        with self.assertRaises(AIReconciliationError):
            validate_ai_financial_consistency(
                [self.suggestion],
                [self.bank],
                [self.accounting],
            )

