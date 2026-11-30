import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import HTTPException

from app.models import (
    MatchStatus,
    Reconciliation,
    ReconciliationMatch,
)
from app.routes.reconciliations import update_suggestion_status


class TestReconciliationReview(unittest.TestCase):

    def setUp(self):
        self.db = MagicMock()

        self.company_id = uuid4()
        self.user_id = uuid4()
        self.access = SimpleNamespace(
            company_id=self.company_id,
            company=SimpleNamespace(id=self.company_id, tenant_id=uuid4()),
            user=SimpleNamespace(id=self.user_id),
        )
        self.reconciliation_id = uuid4()
        self.match_id = uuid4()

        self.reconciliation = MagicMock(spec=Reconciliation)

        self.match = MagicMock(spec=ReconciliationMatch)
        self.match.status = MatchStatus.suggested

        self.reconciliation_query = MagicMock()
        self.match_query = MagicMock()

        self.reconciliation_query.filter.return_value = (
            self.reconciliation_query
        )
        self.reconciliation_query.first.return_value = (
            self.reconciliation
        )

        self.match_query.filter.return_value = self.match_query
        self.match_query.with_for_update.return_value = self.match_query
        self.match_query.first.return_value = self.match

        self.db.query.side_effect = [
            self.reconciliation_query,
            self.match_query,
        ]

    def review(self, new_status):
        return update_suggestion_status(
            reconciliation_id=self.reconciliation_id,
            match_id=self.match_id,
            access=self.access,
            new_status=new_status,
            db=self.db,
        )

    def test_approve_suggestion(self):
        result = self.review(MatchStatus.approved)

        self.assertEqual(result.status, MatchStatus.approved)
        self.assertEqual(result.reviewed_by, self.user_id)
        self.assertIsNotNone(result.reviewed_at)
        self.db.commit.assert_called_once()
        self.db.refresh.assert_called_once_with(self.match)

    def test_reject_suggestion(self):
        result = self.review(MatchStatus.rejected)

        self.assertEqual(result.status, MatchStatus.rejected)
        self.db.commit.assert_called_once()
        self.db.refresh.assert_called_once_with(self.match)

    def test_cannot_review_already_reviewed_suggestion(self):
        self.match.status = MatchStatus.approved

        with self.assertRaises(HTTPException) as context:
            self.review(MatchStatus.rejected)

        self.assertEqual(context.exception.status_code, 409)
        self.db.commit.assert_not_called()

    def test_cannot_review_rejected_suggestion_again(self):
        self.match.status = MatchStatus.rejected

        with self.assertRaises(HTTPException) as context:
            self.review(MatchStatus.approved)

        self.assertEqual(context.exception.status_code, 409)
        self.db.commit.assert_not_called()

    def test_reconciliation_not_found(self):
        self.reconciliation_query.first.return_value = None

        with self.assertRaises(HTTPException) as context:
            self.review(MatchStatus.approved)

        self.assertEqual(context.exception.status_code, 404)
        self.db.commit.assert_not_called()

    def test_match_not_found(self):
        self.match_query.first.return_value = None

        with self.assertRaises(HTTPException) as context:
            self.review(MatchStatus.approved)

        self.assertEqual(context.exception.status_code, 404)
        self.db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
