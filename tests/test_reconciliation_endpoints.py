import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.database import get_db
from app.security import get_current_user
from app.models import MatchStatus
from app.permissions import company_member, company_viewer


class TestReconciliationEndpoints(unittest.TestCase):

    def setUp(self):
        self.db = MagicMock()

        self.company_id = uuid4()
        self.reconciliation_id = uuid4()
        self.match_id = uuid4()

        self.user = SimpleNamespace(
            id=uuid4(),
            is_active=True,
        )

        def override_db():
            yield self.db

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[company_member] = app.dependency_overrides[company_viewer] = (
            lambda: SimpleNamespace(
                company_id=self.company_id,
                company=SimpleNamespace(
                    id=self.company_id,
                    tenant_id=uuid4(),
                ),
                user=self.user,
            )
        )

        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def configure_review_queries(self, status=MatchStatus.suggested):
        reconciliation = SimpleNamespace(
            id=self.reconciliation_id,
            company_id=self.company_id,
        )

        match = SimpleNamespace(
            id=self.match_id,
            reconciliation_id=self.reconciliation_id,
            status=status,
            confidence=Decimal("95.00"),
            rule="ai_similarity",
            explanation="Sugestão de conciliação.",
        )

        reconciliation_query = MagicMock()
        reconciliation_query.filter.return_value = reconciliation_query
        reconciliation_query.first.return_value = reconciliation

        match_query = MagicMock()
        match_query.filter.return_value = match_query
        match_query.with_for_update.return_value = match_query
        match_query.first.return_value = match

        self.db.query.side_effect = [
            reconciliation_query,
            match_query,
        ]

        return match

    def test_approve_suggestion_endpoint(self):
        match = self.configure_review_queries()

        response = self.client.post(
            f"/reconciliations/{self.reconciliation_id}"
            f"/matches/{self.match_id}/approve"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "approved")
        self.assertEqual(match.status, MatchStatus.approved)
        self.db.commit.assert_called_once()

    def test_reject_suggestion_endpoint(self):
        match = self.configure_review_queries()

        response = self.client.post(
            f"/reconciliations/{self.reconciliation_id}"
            f"/matches/{self.match_id}/reject"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "rejected")
        self.assertEqual(match.status, MatchStatus.rejected)
        self.db.commit.assert_called_once()

    def test_cannot_review_suggestion_twice(self):
        self.configure_review_queries(MatchStatus.approved)

        response = self.client.post(
            f"/reconciliations/{self.reconciliation_id}"
            f"/matches/{self.match_id}/reject"
        )

        self.assertEqual(response.status_code, 409)
        self.db.commit.assert_not_called()

    def test_list_matches_returns_empty_list(self):
        reconciliation = SimpleNamespace(
            id=self.reconciliation_id,
            company_id=self.company_id,
        )

        reconciliation_query = MagicMock()
        reconciliation_query.filter.return_value = reconciliation_query
        reconciliation_query.first.return_value = reconciliation

        matches_query = MagicMock()
        matches_query.filter.return_value = matches_query
        matches_query.order_by.return_value = matches_query
        matches_query.all.return_value = []

        self.db.query.side_effect = [
            reconciliation_query,
            matches_query,
        ]

        response = self.client.get(
            f"/reconciliations/{self.reconciliation_id}/matches"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_cannot_access_reconciliation_from_another_company(self):
        reconciliation_query = MagicMock()
        reconciliation_query.filter.return_value = reconciliation_query
        reconciliation_query.first.return_value = None

        self.db.query.return_value = reconciliation_query

        response = self.client.get(
            f"/reconciliations/{self.reconciliation_id}/matches"
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["detail"],
            "Conciliação não encontrada.",
        )

    def test_user_without_company_membership_is_denied(self):
        app.dependency_overrides.pop(company_member)
        app.dependency_overrides.pop(company_viewer)

        app.dependency_overrides[get_current_user] = (
            lambda: self.user
        )

        # Nenhum vinculo encontrado para a empresa.
        self.db.execute.return_value.first.return_value = None

        response = self.client.get(
            f"/reconciliations/{self.reconciliation_id}/matches",
            headers={"X-Company-Id": str(self.company_id)},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["detail"],
            "Empresa não encontrada ou sem acesso.",
        )



    def test_list_matches_groups_bank_and_accounting_transactions(self):
        from datetime import date, datetime, timezone
        from app.models import DocumentSource

        reconciliation = SimpleNamespace(
            id=self.reconciliation_id,
            company_id=self.company_id,
        )

        match = SimpleNamespace(
            id=self.match_id,
            status=MatchStatus.suggested,
            confidence=Decimal("95.00"),
            rule="ai_similarity",
            explanation="Sugestão de conciliação.",
            reviewed_by=None,
            reviewed_at=None,
            review_note=None,
            created_at=datetime.now(timezone.utc),
        )

        bank_transaction = SimpleNamespace(
            id=uuid4(),
            document_id=uuid4(),
            transaction_date=date(2026, 11, 10),
            description="Pagamento fornecedor",
            amount=Decimal("-150.00"),
            row_number=1,
            created_at=datetime.now(timezone.utc),
        )

        accounting_transaction = SimpleNamespace(
            id=uuid4(),
            document_id=uuid4(),
            transaction_date=date(2026, 11, 10),
            description="Despesa fornecedor",
            amount=Decimal("-150.00"),
            row_number=1,
            created_at=datetime.now(timezone.utc),
        )

        reconciliation_query = MagicMock()
        reconciliation_query.filter.return_value = reconciliation_query
        reconciliation_query.first.return_value = reconciliation

        matches_query = MagicMock()
        matches_query.filter.return_value = matches_query
        matches_query.order_by.return_value = matches_query
        matches_query.all.return_value = [match]

        items_query = MagicMock()
        items_query.join.return_value = items_query
        items_query.filter.return_value = items_query
        items_query.order_by.return_value = items_query
        items_query.all.return_value = [
            (self.match_id, bank_transaction, DocumentSource.bank),
            (self.match_id, accounting_transaction, DocumentSource.accounting),
        ]

        self.db.query.side_effect = [
            reconciliation_query,
            matches_query,
            items_query,
        ]

        response = self.client.get(
            f"/reconciliations/{self.reconciliation_id}/matches"
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["status"], "suggested")
        self.assertEqual(len(result[0]["bank_transactions"]), 1)
        self.assertEqual(len(result[0]["accounting_transactions"]), 1)
        self.assertEqual(
            result[0]["bank_transactions"][0]["description"],
            "Pagamento fornecedor",
        )
        self.assertEqual(
            result[0]["accounting_transactions"][0]["description"],
            "Despesa fornecedor",
        )

if __name__ == "__main__":
    unittest.main()
