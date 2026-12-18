from dataclasses import asdict, replace
from hashlib import sha256
import json
from unittest import TestCase
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.api.objective_report import _measurement
from research.evaluation.object_research_metrics import (
    ObjectMetricApproval, ObjectMetricLane, compare_object_research_metrics,
    object_development_cohort_sha256, object_input_sha256,
)
from research.evaluation.research_metrics import MAX_ABS_NUMERIC_VALUE, ResearchMetricSpec, valid_metric_comparison
from research.experiments.research_environment import (
    MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget,
)
from research.kernel import Scope


class FakeVersionedStore:
    def __init__(self):
        self.calls = []
        self.versions = {}

    def copy_verified(self, ref, sink, *, max_bytes):
        self.calls.append((ref, max_bytes))
        for block in self.versions[ref]:
            sink.write(block)


class ObjectMetricsTests(TestCase):
    def setUp(self):
        self.store = FakeVersionedStore()
        self.scope = Scope.parse(uuid4(), uuid4())
        self.split = uuid4()
        self.env = ResearchEnvironment(
            self.scope.workspace_id, self.scope.project_id, "docker.io/library/python@sha256:" + "1" * 64,
            ResearchResourceBudget(1, 256*MIB, 128*MIB, 35, 8, 4, 128*MIB, 64, 32, MIB, MIB,
                                   128*1024, 0, 0, 0, 4096, 250, 1400, MIB),
            datasets=(ObjectDatasetHandle(self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(),
                                          "2" * 64, "3" * 64, 5000, "application/json",
                                          "development_features"),),
        )
        self.cases = [
            {"sample_id": "first", "candidate_ids": ["m1", "m2"], "target": {"m1": 1}},
            {"sample_id": "second", "candidate_ids": ["m3", "m4"], "target": {"m4": 2}},
        ]
        self.base = self.lane("a", [["m2", "m1"], ["m4", "m3"]])
        self.cand = self.lane("b", [["m1", "m2"], ["m4", "m3"]])
        self.spec = ResearchMetricSpec("ndcg_at_k", 1)
        self.approval = self.approve(self.spec, self.cases, self.base, self.cand, output_limit=2)

    def lane(self, version, predictions):
        data = predictions if type(predictions) is bytes else json.dumps(predictions).encode("utf-8")
        digest = sha256(data).hexdigest()
        attempt = uuid4()
        ref = ObjectRef(
            "ar-artifacts", f"research-results/{self.scope.workspace_id}/{self.scope.project_id}/"
            f"{attempt}/predictions/{digest}", str(uuid4()), digest, len(data),
        )
        self.store.versions[ref] = (data[:2], data[2:])
        return ObjectMetricLane(
            self.scope, attempt, version * 64, self.env.environment_sha256, object_input_sha256(self.env),
            "Microsandbox-native", self.env.image_digest, 0, ref,
        )

    def approve(self, spec, cases, baseline, candidate, output_limit=None):
        digest = object_development_cohort_sha256(
            environment=self.env, spec=spec, development_split_id=self.split, cases=cases,
        )
        return ObjectMetricApproval(
            spec, self.scope, self.split, self.env.environment_sha256, object_input_sha256(self.env), digest,
            "Microsandbox-native", baseline.workspace_version_sha256, candidate.workspace_version_sha256,
            baseline.receipt_sha256, candidate.receipt_sha256, output_limit,
        )

    def evaluate(self, **changes):
        return compare_object_research_metrics(**({
            "approval": self.approval, "environment": self.env, "baseline": self.base,
            "candidate": self.cand, "cases": self.cases, "store": self.store,
        } | changes))

    def test_read_exact_versions_and_score_rankings(self):
        result = self.evaluate()
        self.assertEqual((result.samples, result.baseline_score, result.candidate_score, result.improvement),
                         (2, .5, 1., .5))
        self.assertEqual(self.store.calls, [(self.base.predictions, 128*1024), (self.cand.predictions, 128*1024)])
        self.assertEqual(result.candidate_receipt_sha256, self.approval.candidate_receipt_sha256)

    def test_scalar_boundary_predictions_produce_reportable_double_bound_error(self):
        bound = MAX_ABS_NUMERIC_VALUE
        cases = [{"sample_id": "boundary", "target": -bound}]
        baseline, candidate = self.lane("a", [0]), self.lane("b", [bound])
        for metric in ("mae", "rmse"):
            with self.subTest(metric=metric):
                spec = ResearchMetricSpec(metric)
                approval = self.approve(spec, cases, baseline, candidate)
                result = self.evaluate(approval=approval, baseline=baseline, candidate=candidate, cases=cases)
                self.assertEqual((result.baseline_score, result.candidate_score,
                                  result.candidate_minus_baseline, result.improvement),
                                 (bound, 2 * bound, bound, -bound))
                self.assertEqual(_measurement({"numeric_result": asdict(result)}),
                                 (metric, 1, bound, 2 * bound, "minimize"))
                wrong_delta = asdict(result) | {"candidate_minus_baseline": -bound}
                self.assertIsNone(_measurement({"numeric_result": wrong_delta}))
                exceeded = self.lane("b", [bound + 1])
                illegal = self.approve(spec, cases, baseline, exceeded)
                with self.assertRaisesRegex(ValueError, "bounded numeric predictions"):
                    self.evaluate(approval=illegal, baseline=baseline, candidate=exceeded, cases=cases)

    def test_aggregate_predicate_checks_limit_delta_and_metric_direction(self):
        bound = MAX_ABS_NUMERIC_VALUE
        regression = ResearchMetricSpec("mae")
        ranking = ResearchMetricSpec("ndcg_at_k", 2)
        self.assertTrue(valid_metric_comparison(regression, 0, 2*bound, 2*bound, improvement=-2*bound))
        self.assertFalse(valid_metric_comparison(regression, 0, 2*bound + 1, 2*bound + 1))
        self.assertFalse(valid_metric_comparison(regression, 0, 2*bound, 2*bound, improvement=2*bound))
        self.assertFalse(valid_metric_comparison(regression, 0, 2*bound, 2*bound, improvement=None))
        self.assertTrue(valid_metric_comparison(ranking, 0, 1, 1, improvement=1))
        self.assertFalse(valid_metric_comparison(ranking, 0, 1.01, 1.01))
        self.assertFalse(valid_metric_comparison(ranking, 1, 1, 0.0001))

    def test_larger_regression_cohort_uses_v2_sample_cap_not_v1(self):
        cases = [{"sample_id": f"case-{n}", "target": 2} for n in range(225)]
        baseline, candidate = self.lane("a", [1] * 225), self.lane("b", [2] * 225)
        approval = self.approve(ResearchMetricSpec("mae"), cases, baseline, candidate)
        result = self.evaluate(approval=approval, cases=cases, baseline=baseline, candidate=candidate)
        self.assertEqual((result.samples, result.baseline_score, result.candidate_score, result.improvement),
                         (225, 1., 0., 1.))
        with self.assertRaisesRegex(ValueError, "sample sequence"):
            self.evaluate(approval=approval, cases=cases + cases[:26], baseline=baseline, candidate=candidate)

    def test_tampered_pins_and_cross_scope_rejected_before_any_fetch(self):
        for ref in (
            replace(self.cand.predictions, bucket="ar-benchmarks"),
            replace(self.cand.predictions, key=self.base.predictions.key),
            replace(self.cand.predictions, version_id="null"),
            replace(self.cand.predictions, version_id="new-version"),
            replace(self.cand.predictions, size_bytes=128*1024+1),
        ):
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError, "reference"):
                self.evaluate(candidate=replace(self.cand, predictions=ref))
        for candidate in (
            replace(self.cand, scope=Scope.parse(uuid4(), self.scope.project_id)),
            replace(self.cand, exit_code=1), replace(self.cand, input_sha256="0"*64),
        ):
            with self.subTest(candidate=candidate), self.assertRaisesRegex(ValueError, "receipt"):
                self.evaluate(candidate=candidate)
        with self.assertRaisesRegex(ValueError, "cohort"):
            self.evaluate(cases=self.cases[::-1])
        with self.assertRaisesRegex(ValueError, "cohort"):
            self.evaluate(approval=replace(self.approval, development_split_id=uuid4()))
        self.assertEqual(self.store.calls, [])

    def test_store_cannot_silently_replace_verified_bytes(self):
        original = b"".join(self.store.versions[self.cand.predictions])
        for blocks, message in [
            ((original + b"x",), "exceeded"),
            ((b"x" + original[1:],), "checksum|sealed object"),
            ((original[:-1],), "checksum|sealed object"),
        ]:
            self.store.versions[self.cand.predictions] = blocks
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.evaluate()

    def test_predictions_are_not_console_or_reported_scores(self):
        for data in (b'{"score":1}', b'[[{"x":1,"x":2}],[]]', b"[[NaN],[]]", b"\xff", [["m1","m1"],[]]):
            bad = self.lane("b", data)
            approval = self.approve(self.spec, self.cases, self.base, bad, output_limit=2)
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.evaluate(approval=approval, candidate=bad)

    def test_cases_have_separate_byte_and_candidate_caps(self):
        oversized = self.cases[:]
        oversized[0] = oversized[0] | {"candidate_ids": [f"m{n}" for n in range(1401)]}
        with self.assertRaisesRegex(ValueError, "candidate universe"):
            self.evaluate(cases=oversized)
        smaller = replace(self.env, resources=replace(self.env.resources, max_evaluation_bytes=12))
        with self.assertRaisesRegex(ValueError, "byte limit"):
            object_development_cohort_sha256(
                environment=smaller, spec=self.spec, development_split_id=self.split, cases=self.cases,
            )

