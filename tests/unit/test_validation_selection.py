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

    def test_mrr_breaks_equal_recall_before_experiment_id(self):
        baseline, earlier, better_mrr = (UUID(int=index) for index in range(1, 4))
        rows = [(baseline, "baseline", 0.5, True, 0.4),
                (earlier, "candidate", 0.8, True, 0.2),
                (better_mrr, "candidate", 0.8, True, 0.6)]
        self.assertEqual(choose_candidate(rows, 0.1).candidate, better_mrr)

    def test_non_finite_score_is_inconclusive_and_never_seals_holdout(self):
        baseline, candidate = uuid4(), uuid4()
        for metric in (Decimal("NaN"), float("inf"), -1, 2):
            decision = choose_candidate([(baseline, "baseline", 0.5, True),
                                         (candidate, "candidate", metric, True)], 0)
            self.assertTrue(decision.inconclusive)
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

    def test_all_ineligible_candidates_preserve_baseline_without_selecting_one(self):
        baseline = uuid4()
        rows = [(baseline, "baseline", 0.5, True), (uuid4(), "candidate", 0.9, False)]
        decision = choose_candidate(rows, 0.0)
        self.assertEqual(decision.baseline, baseline)
        self.assertIsNone(decision.candidate)
        self.assertFalse(decision.improved)
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            None, ("running", 4, uuid4(), uuid4(), 0, 0, None, None, False), ({"bm25_b": 0.75}, None),
        ]
        with patch("research.persistence.report_publication.validation_scores", return_value=rows):
            values, stage, status = _projection(cursor, (uuid4(), uuid4(), uuid4()))
        self.assertEqual((stage, status), ("validation", "running"))
        self.assertEqual(values[-4:], (0.5, None, {"bm25_b": 0.75}, None))

    def test_failed_baseline_publishes_inconclusive_after_other_candidates_finish(self):
        baseline, candidate = uuid4(), uuid4()
        failed_baseline = (baseline, "baseline", None, None, None, "failed")
        self.assertIsNone(choose_candidate([failed_baseline, (candidate, "candidate", None, None)], 0.0))
        rows = [failed_baseline, (candidate, "candidate", 0.9, True)]
        decision = choose_candidate(rows, 0.0)
        self.assertTrue(decision.inconclusive)
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            None, ("running", 4, uuid4(), uuid4(), 0, 0, None, None, False), ({"bm25_b": 0.75}, None),
        ]
        with patch("research.persistence.report_publication.validation_scores", return_value=rows):
            values, stage, status = _projection(cursor, (uuid4(), uuid4(), uuid4()))
        self.assertEqual((stage, status, values[-4:-2]), ("inconclusive", "running", (None, None)))

    def test_reservation_conflict_marks_finalization_unavailable(self):
        cursor = MagicMock()
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        campaign, finalization, split, corpus = (uuid4() for _ in range(4))
        cursor.fetchall.return_value = [(campaign, finalization, split, corpus, "frozen", 1)]
        cursor.fetchone.side_effect = [(1,), None, None, (1,)]

        @contextmanager
        def transaction(*args):
            yield cursor

        benchmark = MagicMock(exposure_digest="canonical-query-digest", queries={"q": "holdout question"})
        with (
            patch("research.evaluation.holdout_reservation.evaluator_cursor", transaction),
            patch("research.evaluation.holdout_reservation.frozen_inputs", return_value=(None, {"document"})),
            patch("research.evaluation.holdout_reservation.read_frozen_inputs", return_value=benchmark),
            patch("research.evaluation.holdout_reservation.store_versioned_json") as store,
        ):
            self.assertTrue(reserve_pending_holdouts(object(), object(), scope=scope))
        store.assert_not_called()
        reservation, lookup, _, unavailable = cursor.execute.call_args_list[-4:]
        self.assertIn("INSERT INTO vault.holdout_consumptions", reservation.args[0])
        self.assertEqual(reservation.args[1][0], "canonical-query-digest")
        self.assertEqual(lookup.args[1][-1], "canonical-query-digest")
        self.assertIn("ar.mark_holdout_release_failed", unavailable.args[0])

        cursor.reset_mock()
        cursor.fetchone.side_effect = [(1,), None, (1,)]
        with (
            patch("research.evaluation.holdout_reservation.evaluator_cursor", transaction),
            patch("research.evaluation.holdout_reservation.frozen_inputs", return_value=(None, {"document"})),
            patch("research.evaluation.holdout_reservation.read_frozen_inputs", return_value=benchmark),
            patch("research.evaluation.holdout_reservation.store_versioned_json", return_value="v1") as store,
        ):
            self.assertTrue(reserve_pending_holdouts(object(), object(), scope=scope))
        self.assertEqual(store.call_args.args[1], "ar-holdout-queries")
        self.assertEqual(store.call_args.args[3], b'{"q":"holdout question"}')
        self.assertIn("INSERT INTO vault.holdout_query_releases", cursor.execute.call_args.args[0])
        self.assertTrue(all("ar.mark_holdout_release_failed" not in call.args[0]
                            for call in cursor.execute.call_args_list))
