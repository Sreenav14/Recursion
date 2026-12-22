"""Validate the synthetic UI evidence guard without running another scorer."""

from copy import deepcopy
from dataclasses import asdict, replace
from unittest import TestCase
from uuid import uuid4

from research.evaluation.research_metrics import ResearchMetricResult
from research.persistence.object_result_transport import OBJECT_EXECUTION_PROFILE, _expected_attempt
from tests.e2e.isolated_two_round_evaluation import RoundEvidence, verify_second_round_selection, verify_two_rounds
from . import test_object_research_metrics as fixtures


class IsolatedTwoRoundEvidenceTests(TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectMetricsTests()
        self.fixture.setUp()
        self.plan = uuid4()
        self.first = self.round("b", 2.5)
        self.second = self.round("c", 0.0)

    def round(self, candidate_version, score):
        f = self.fixture
        comparison = uuid4()

        def lane(role, version):
            template = f.lane(version, [1, 2])
            attempt = _expected_attempt(f.scope, self.plan, comparison, role)
            ref = replace(template.predictions, key=(f"research-results/{f.scope.workspace_id}/{f.scope.project_id}/"
                                                     f"{attempt}/predictions/{template.predictions.sha256}"))
            pinned = replace(template, attempt_id=attempt, predictions=ref)
            return asdict(pinned) | {"attempt_id": str(attempt)}, pinned.receipt_sha256

        baseline, baseline_receipt = lane("baseline", "a")
        candidate, candidate_receipt = lane("candidate", candidate_version)
        claim = {"id": str(uuid4()), "fence": 2, "execution_profile": OBJECT_EXECUTION_PROFILE,
                 "environment": f.env.provenance(), "environment_sha256": f.env.environment_sha256,
                 "image_digest": f.env.image_digest, "metric": "mae", "k": None, "case_count": 2,
                 "development_split_id": str(f.split), "input_sha256": baseline["input_sha256"],
                 "protected_cohort_sha256": "d" * 64, "runtime_version": baseline["runtime_version"],
                 "baseline_version": "a" * 64, "candidate_version": candidate_version * 64,
                 "baseline_receipt_sha256": baseline_receipt, "candidate_receipt_sha256": candidate_receipt,
                 "case_object": {"bucket": "ar-benchmarks", "key": "fixture/development/cases.json",
                                 "version_id": "exact-case-version", "sha256": "e" * 64, "size_bytes": 24},
                 "pair": {"baseline": baseline, "candidate": candidate}}
        result = ResearchMetricResult("mae", None, "minimize", 2, 1.0, score, score-1, 1-score,
                                      baseline_receipt, candidate_receipt)
        return RoundEvidence(comparison, uuid4(), "1" * 64, "2" * 64, "3" * 64, claim, result)

    def verify(self, successor, *, parent="b" * 64):
        verify_two_rounds(self.fixture.scope, self.plan, self.first, successor, parent_version=parent)

    def test_exact_frozen_comparison_allows_distinct_rounds(self):
        self.verify(self.second)

    def test_successor_cannot_change_cohort_case_version_contract_or_parent(self):
        for changes in (
            {"claim": self.second.claim | {"protected_cohort_sha256": "e" * 64}},
            {"claim": self.second.claim | {"case_object": self.second.claim["case_object"] | {"version_id": "another-version"}}},
            {"feature_object_sha256": "5" * 64}, {"baseline_contract_sha256": "5" * 64},
            {"evaluation_contract_sha256": "5" * 64},
        ):
            with self.subTest(fields=list(changes)), self.assertRaisesRegex(ValueError, "frozen comparison"):
                self.verify(replace(self.second, **changes))
        with self.assertRaisesRegex(ValueError, "candidate lineage"):
            self.verify(self.second, parent="f" * 64)

    def test_both_rounds_require_an_actual_case_version(self):
        for version in ("", "   ", " null "):
            def unversioned(record):
                return replace(record, claim=record.claim | {"case_object": record.claim["case_object"] | {"version_id": version}})
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "immutable development case object"):
                verify_two_rounds(self.fixture.scope, self.plan, unversioned(self.first), unversioned(self.second),
                                  parent_version="b" * 64)

    def test_numeric_equality_cannot_hide_malformed_case_count(self):
        with self.assertRaisesRegex(ValueError, "score does not match"):
            self.verify(replace(self.second, claim=self.second.claim | {"case_count": 2.0}))

    def test_successor_cannot_change_frozen_baseline_score(self):
        # Each round is internally consistent, but the reference score changed.
        result = replace(self.second.result, baseline_score=2.0, candidate_minus_baseline=-2.0, improvement=2.0)
        with self.assertRaisesRegex(ValueError, "frozen comparison"):
            self.verify(replace(self.second, result=result))

    def test_successor_cannot_reuse_parent_score_or_attempt(self):
        with self.assertRaisesRegex(ValueError, "score does not match"):
            self.verify(replace(self.second, result=self.first.result))
        wrong_attempt = deepcopy(self.second.claim)
        wrong_attempt["pair"]["candidate"] = self.first.claim["pair"]["candidate"]
        with self.assertRaisesRegex(ValueError, "exact attempt"):
            self.verify(replace(self.second, claim=wrong_attempt))
        with self.assertRaisesRegex(ValueError, "fresh jobs"):
            self.verify(replace(self.second, execution_job_id=self.first.execution_job_id))

    def test_second_round_cannot_select_a_gain_below_the_frozen_threshold_or_a_tie(self):
        keep = {"action": "keep_candidate", "reason": "development_improvement_threshold_met"}
        retain = {"action": "retain_baseline", "reason": "iteration_limit_without_threshold_improvement"}
        for score, threshold, expected in ((0.0, 1.0, keep), (0.75, 0.5, retain), (1.0, 0.0, retain)):
            with self.subTest(score=score, threshold=threshold):
                revised = self.round("c", score)
                args = self.fixture.scope, self.plan, self.first, revised
                kwargs = {"parent_version": "b" * 64, "minimum_improvement": threshold,
                          "evaluator_build_before": "7" * 64, "evaluator_build_after": "7" * 64}
                verify_second_round_selection(*args, **kwargs, disposition=expected)
                with self.assertRaisesRegex(ValueError, "stored disposition"):
                    verify_second_round_selection(*args, **kwargs, disposition=retain if expected == keep else keep)

    def test_selection_rejects_missing_malformed_or_changed_evaluator_build(self):
        for before, after, error in ((None, "7" * 64, "require exact SHA-256"),
                                     ("7" * 64, "7" * 40, "require exact SHA-256"),
                                     ("0" * 64, "0" * 64, "require exact SHA-256"),
                                     ("7" * 64, "8" * 64, "build changed")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                verify_second_round_selection(
                    self.fixture.scope, self.plan, self.first, self.second,
                    parent_version="b" * 64, minimum_improvement=1.0,
                    disposition={"action": "keep_candidate", "reason": "development_improvement_threshold_met"},
                    evaluator_build_before=before, evaluator_build_after=after,
                )
