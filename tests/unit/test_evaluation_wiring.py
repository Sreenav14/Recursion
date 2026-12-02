"""Wiring proof for the official evaluation path (Slice 0, Agent C).

Drives the REAL evaluator writer (evaluation/records.py) and the shared
holdout registry (evaluation/registry.py) the way campaigns finalization
will: attempts are registered UUIDs before scoring, validation is scored
through the writer, and the holdout is consumed through the registry —
a second registry over the same store is refused.
"""

import hashlib
import threading
import unittest
from uuid import UUID, uuid4

from research.evaluation.metrics import score_rankings
from research.evaluation.records import (
    EVALUATOR_ROLE,
    STAGES,
    AttemptRecord,
    InMemoryEvaluationWriter,
)
from research.evaluation.registry import HoldoutRegistry, HoldoutStore

LABELS = {"q1": {"d1"}, "q2": {"d2"}, "q3": {"d3"}}
DOCUMENT_IDS = {"d1", "d2", "d3", "d4"}
BASELINE_RANKINGS = {"q1": ["d4", "d1"], "q2": ["d4"], "q3": ["d4", "d3"]}
CANDIDATE_RANKINGS = {"q1": ["d1"], "q2": ["d2"], "q3": ["d3"]}
HOLDOUT_DIGEST = hashlib.sha256(b"frozen-holdout-labels").hexdigest()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class HoldoutRegistryTests(unittest.TestCase):
    def setUp(self):
        self.workspace = uuid4()
        self.store = HoldoutStore()
        self.registry = HoldoutRegistry(self.store)

    def test_consume_is_true_exactly_once(self):
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertFalse(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertTrue(self.registry.consumed(self.workspace, HOLDOUT_DIGEST))

    def test_second_registry_over_the_same_store_is_refused(self):
        other_instance = HoldoutRegistry(self.store)
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertFalse(other_instance.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertTrue(other_instance.consumed(self.workspace, HOLDOUT_DIGEST))

    def test_consumed_does_not_consume(self):
        self.assertFalse(self.registry.consumed(self.workspace, HOLDOUT_DIGEST))
        self.assertFalse(self.registry.consumed(self.workspace, HOLDOUT_DIGEST))
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST))

    def test_consumption_is_scoped_per_workspace(self):
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertTrue(self.registry.consume(uuid4(), HOLDOUT_DIGEST))

    def test_digest_is_canonicalized_to_lowercase(self):
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST.upper()))
        self.assertTrue(self.registry.consumed(self.workspace, HOLDOUT_DIGEST))
        self.assertFalse(self.registry.consume(self.workspace, HOLDOUT_DIGEST))

    def test_invalid_digests_are_rejected(self):
        for bad in ("", "abc", "g" * 64, "a" * 63, "a" * 65, None, 42):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.registry.consume(self.workspace, bad)

    def test_workspace_must_be_a_uuid(self):
        with self.assertRaises(ValueError):
            self.registry.consume("not-a-uuid", HOLDOUT_DIGEST)

    def test_concurrent_consumers_get_exactly_one_true(self):
        results = []
        threads = [
            threading.Thread(
                target=lambda: results.append(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
            )
            for _ in range(16)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [False] * 15 + [True])


class OfficialEvaluationWiringTests(unittest.TestCase):
    def setUp(self):
        self.workspace, self.project, self.campaign = uuid4(), uuid4(), uuid4()
        self.baseline_experiment, self.candidate_experiment = uuid4(), uuid4()
        self.validation_split = uuid4()
        self.writer = InMemoryEvaluationWriter()
        self.writer.register_split(self.workspace, self.project, self.validation_split, "validation")
        self.attempts = {}
        for side, experiment in (
            ("baseline", self.baseline_experiment), ("candidate", self.candidate_experiment),
        ):
            for purpose in ("validation", "confirmation"):
                attempt_id = uuid4()
                self.writer.register_attempt(AttemptRecord(
                    self.workspace, self.project, self.campaign, experiment, attempt_id,
                    purpose=purpose, status="succeeded",
                ))
                self.attempts[(side, purpose)] = attempt_id
        self.store = HoldoutStore()
        self.registry = HoldoutRegistry(self.store)

    def _record(self, side, experiment, stage, metrics, passed):
        return self.writer.record_evaluation(
            role=EVALUATOR_ROLE,
            workspace_id=self.workspace, project_id=self.project, campaign_id=self.campaign,
            experiment_id=experiment, attempt_id=self.attempts[(side, stage)],
            split_id=self.validation_split, stage=stage,
            evaluation_key=f"{side}-{stage}", evaluator_build="evaluator-wiring-test",
            input_sha256=_sha256(f"{side}-{stage}-inputs"), passed=passed, metrics=metrics,
        )

    def _score(self, rankings):
        return score_rankings(LABELS, rankings, document_ids=DOCUMENT_IDS)

    def test_attempts_are_registered_uuids_before_scoring(self):
        for attempt_id in self.attempts.values():
            self.assertIsInstance(attempt_id, UUID)
        with self.assertRaises(ValueError):
            self.writer.record_evaluation(
                role=EVALUATOR_ROLE,
                workspace_id=self.workspace, project_id=self.project, campaign_id=self.campaign,
                experiment_id=self.baseline_experiment, attempt_id=uuid4(),
                split_id=self.validation_split, stage="validation",
                evaluation_key="ghost", evaluator_build="evaluator-wiring-test",
                input_sha256=_sha256("ghost"), passed=True, metrics=self._score(BASELINE_RANKINGS),
            )

    def test_full_official_path_validation_then_sealed_confirmation(self):
        baseline_metrics = self._score(BASELINE_RANKINGS)
        candidate_metrics = self._score(CANDIDATE_RANKINGS)
        self.assertAlmostEqual(baseline_metrics.recall_at_10, 2 / 3)
        self.assertEqual(candidate_metrics.recall_at_10, 1.0)

        # Validation split, scored through the official writer.
        self._record("baseline", self.baseline_experiment, "validation", baseline_metrics, passed=True)
        self._record("candidate", self.candidate_experiment, "validation", candidate_metrics, passed=True)

        # Holdout confirmation is sealed by the shared registry, then scored
        # (confirmation reads the validation split per migration 0003).
        self.assertTrue(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self._record("baseline", self.baseline_experiment, "confirmation", baseline_metrics, passed=False)
        self._record("candidate", self.candidate_experiment, "confirmation", candidate_metrics, passed=True)

        # The same holdout can never be consumed again — not by this
        # registry, and not by a second instance over the same store.
        self.assertFalse(self.registry.consume(self.workspace, HOLDOUT_DIGEST))
        self.assertFalse(HoldoutRegistry(self.store).consume(self.workspace, HOLDOUT_DIGEST))

        # Official records exist for both experiments, with the stage/split
        # vocabulary of migration 0003 and the writer's metric rows.
        for experiment, expected_passed in (
            (self.baseline_experiment, (True, False)), (self.candidate_experiment, (True, True)),
        ):
            records = self.writer.evaluations_for(self.workspace, self.project, self.campaign, experiment)
            self.assertEqual([r.stage for r in records], ["validation", "confirmation"])
            for record, passed in zip(records, expected_passed):
                self.assertIn(record.stage, STAGES)
                self.assertEqual(record.split_id, self.validation_split)
                self.assertEqual(record.passed, passed)
                self.assertEqual(
                    [m.name for m in record.metrics], ["recall_at_10", "mrr_at_10"],
                )
                self.assertEqual(len(record.fingerprint), 64)
        candidate_confirmation = self.writer.evaluations_for(
            self.workspace, self.project, self.campaign, self.candidate_experiment,
        )[1]
        self.assertEqual(candidate_confirmation.metrics[0].value, 1.0)

    def test_duplicate_official_scoring_is_rejected(self):
        metrics = self._score(CANDIDATE_RANKINGS)
        self._record("candidate", self.candidate_experiment, "validation", metrics, passed=True)
        with self.assertRaises(ValueError):
            self._record("candidate", self.candidate_experiment, "validation", metrics, passed=True)


if __name__ == "__main__":
    unittest.main()
