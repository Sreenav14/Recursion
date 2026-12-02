import unittest
from decimal import Decimal
from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from research.persistence.report_publication import _projection
from research.persistence.validation_selection import choose_candidate
from research.evaluation.holdout_reservation import reserve_pending_holdouts
from research.kernel import Scope


class TestValidationSelection(unittest.TestCase):
    def test_missing_result_defers_candidate_selection(self):
        rows = [(uuid4(), "baseline", 0.5, True), (uuid4(), "candidate", 0.8, True),
                (uuid4(), "candidate", None, None)]
        self.assertIsNone(choose_candidate(rows, 0.05))

    def test_ties_are_stable_and_equal_to_threshold_does_not_qualify(self):
        baseline, chosen, other = UUID(int=1), UUID(int=2), UUID(int=3)
        rows = [(baseline, "baseline", Decimal("0.5"), True),
                (other, "candidate", Decimal("0.6"), True),
                (chosen, "candidate", Decimal("0.6"), True)]
        decision = choose_candidate(rows, Decimal("0.1"))
        self.assertEqual(decision.candidate, chosen)
        self.assertFalse(decision.improved)

    def test_keep_baseline_report_uses_validation_without_a_finalization(self):
        cursor = MagicMock()
        protocol, dataset = uuid4(), uuid4()
        cursor.fetchone.side_effect = [
            None, ("running", 4, protocol, dataset, Decimal(".1"), 0, None, None, False),
            ({"bm25_b": 0.75}, {"bm25_b": 0.0}),
        ]
        rows = [(uuid4(), "baseline", 0.5, True), (uuid4(), "candidate", 0.6, True)]
        with patch("research.persistence.report_publication.validation_scores", return_value=rows):
            project = _projection(cursor, (uuid4(), uuid4(), uuid4()))
        values, stage, status = project
        self.assertEqual((stage, status), ("validation", "running"))
        self.assertIsNone(values[0])

    def test_reservation_conflict_marks_finalization_unavailable(self):
        cursor = MagicMock()
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        campaign, finalization, split, corpus = (uuid4() for _ in range(4))
        cursor.fetchall.return_value = [(campaign, finalization, split, corpus, "frozen", 1)]
        cursor.fetchone.return_value = None

        @contextmanager
        def transaction(*args):
            yield cursor

        benchmark = MagicMock(exposure_digest="canonical-query-digest")
        with (
            patch("research.evaluation.holdout_reservation.evaluator_cursor", transaction),
            patch("research.evaluation.holdout_reservation.frozen_inputs", return_value=(None, {"document"})),
            patch("research.evaluation.holdout_reservation.read_frozen_inputs", return_value=benchmark),
        ):
            self.assertTrue(reserve_pending_holdouts(object(), object(), scope=scope))
        reservation, unavailable = cursor.execute.call_args_list[-2:]
        self.assertIn("INSERT INTO vault.holdout_consumptions", reservation.args[0])
        self.assertEqual(reservation.args[1][0], "canonical-query-digest")
        self.assertIn("ar.mark_holdout_unavailable", unavailable.args[0])
