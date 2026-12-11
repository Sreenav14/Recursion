"""Research-agnostic metric contracts score predictions, not guest claims."""

import json
from dataclasses import asdict, replace
from hashlib import sha256
from math import log2, sqrt
from unittest import TestCase

from research.evaluation.research_metrics import (
    ResearchMetricApproval, ResearchMetricLane, ResearchMetricSpec, compare_research_metrics, protected_cohort_sha256,
)
from research.experiments.sandbox import ExecutionReceipt, Output
from research.kernel import fingerprint


class ResearchMetricTest(TestCase):
    public_input = b'{"public_features":["first","second"]}'
    sample_ids = ("sample-a", "sample-b")
    runtime = "isolated-test-runtime"
    image = "sha256:" + "b" * 64
    profile = "research-metrics-v1"

    def lane(self, workspace, value, *, raw=False, artifact=None):
        proof = {"profile": self.profile, "workspace_version_sha256": workspace,
                 "input_sha256": sha256(self.public_input).hexdigest(), "launcher_sha256": "d" * 64}
        receipt = ExecutionReceipt(
            self.runtime, self.image, 0,
            Output.capture(value if raw else json.dumps(value).encode()), Output.capture(b""),
            Output.capture(artifact if artifact is not None else json.dumps(proof).encode()), None, None, None,
        )
        return ResearchMetricLane(workspace, fingerprint(receipt.serialize()), fingerprint(proof), receipt)

    def arguments(self, spec, labels, baseline, candidate, candidate_ids=None):
        source_digest = sha256(self.public_input).hexdigest()
        return dict(
            approval=ResearchMetricApproval(
                spec, self.profile, self.runtime, self.image, source_digest,
                protected_cohort_sha256(spec=spec, input_sha256=source_digest, sample_ids=self.sample_ids,
                                        protected_labels=labels, public_candidate_ids=candidate_ids),
                baseline.workspace_version_sha256, candidate.workspace_version_sha256,
            ),
            baseline=baseline, candidate=candidate, public_input=self.public_input,
            sample_ids=self.sample_ids, protected_labels=labels, public_candidate_ids=candidate_ids,
        )

    def test_measures_mae_and_rmse_and_reports_directional_baseline_delta(self):
        baseline, candidate = self.lane("a" * 64, [0, 6]), self.lane("b" * 64, [2, 4])
        for spec, expected_baseline, expected_candidate in (
            (ResearchMetricSpec("mae"), 2.5, 0.5),
            (ResearchMetricSpec("rmse"), sqrt(6.5), sqrt(0.5)),
        ):
            with self.subTest(metric=spec.metric):
                result = compare_research_metrics(**self.arguments(spec, [2, 3], baseline, candidate))
                self.assertAlmostEqual(result.baseline_score, expected_baseline)
                self.assertAlmostEqual(result.candidate_score, expected_candidate)
                self.assertEqual(result.direction, "minimize")
                self.assertGreater(result.improvement, 0)
                self.assertEqual(result.improvement, -result.candidate_minus_baseline)
                self.assertNotIn("protected_labels", asdict(result))

    def test_computes_macro_recall_and_graded_ndcg_from_private_judgments(self):
        labels = [{"A": 3, "B": 1}, {"D": 2}]
        universe = [["A", "B", "C"], ["D", "E"]]
        baseline = self.lane("a" * 64, [["C", "B"], ["E"]])
        candidate = self.lane("b" * 64, [["A", "B"], ["D", "E"]])
        recall = compare_research_metrics(**self.arguments(
            ResearchMetricSpec("recall_at_k", 2), labels, baseline, candidate, universe,
        ))
        self.assertEqual((recall.baseline_score, recall.candidate_score, recall.improvement), (0.25, 1.0, 0.75))
        self.assertEqual(recall.direction, "maximize")
        ndcg = compare_research_metrics(**self.arguments(
            ResearchMetricSpec("ndcg_at_k", 2), labels, baseline, candidate, universe,
        ))
        self.assertAlmostEqual(ndcg.baseline_score, (1 / log2(3)) / (7 + 1 / log2(3)) / 2)
        self.assertEqual(ndcg.candidate_score, 1.0)
        self.assertEqual(ndcg.improvement, ndcg.candidate_minus_baseline)

    def test_rejects_false_precision_and_unapproved_metric_contracts(self):
        for metric, k in (("arbitrary", None), ("mae", 2), ("ndcg_at_k", True), ("recall_at_k", 0)):
            with self.subTest(metric=metric, k=k), self.assertRaises(ValueError):
                ResearchMetricSpec(metric, k)
        baseline = self.lane("a" * 64, [0, 1])
        for prediction in ({"claimed_score": 1}, [True, 1], ["1", 1], [1], [10**13, 1], [float("nan"), 1]):
            candidate = self.lane("b" * 64, prediction)
            with self.subTest(prediction=prediction), self.assertRaises(ValueError):
                compare_research_metrics(**self.arguments(ResearchMetricSpec("mae"), [0, 1], baseline, candidate))

    def test_rejects_invalid_or_unapproved_retrieval_ids(self):
        baseline = self.lane("a" * 64, [["A"], ["C"]])
        for ranking in ([["A", "A"], ["C"]], [["Z"], ["C"]], [["A", "B", "C"], ["C"]], [["A"], [1]]):
            candidate = self.lane("b" * 64, ranking)
            with self.subTest(ranking=ranking), self.assertRaisesRegex(ValueError, "unique ranked identifiers"):
                compare_research_metrics(**self.arguments(
                    ResearchMetricSpec("recall_at_k", 2), [{"A": 1}, {"C": 2}],
                    baseline, candidate, [["A", "B", "C"], ["C"]],
                ))

    def test_pins_inputs_private_targets_metric_and_sample_order(self):
        baseline, candidate = self.lane("a" * 64, [0, 1]), self.lane("b" * 64, [0, 2])
        args = self.arguments(ResearchMetricSpec("mae"), [0, 2], baseline, candidate)
        for changes in (
            {"public_input": b'tampered'},
            {"sample_ids": list(reversed(self.sample_ids))},
            {"protected_labels": [0, 1]},
            {"approval": replace(args["approval"], spec=ResearchMetricSpec("rmse"))},
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "approved digest"):
                compare_research_metrics(**(args | changes))

    def test_fails_closed_on_replayed_or_modified_receipts_and_duplicate_json_fields(self):
        baseline, candidate = self.lane("a" * 64, [0, 3]), self.lane("b" * 64, [0, 2])
        args = self.arguments(ResearchMetricSpec("mae"), [0, 2], baseline, candidate)
        for invalid, error in (
            (replace(candidate, receipt=baseline.receipt), "durable receipt pin"),
            (replace(candidate, provenance_sha256="c" * 64), "trusted runner handoff"),
            (self.lane("b" * 64, [0, 2], artifact=b'{"profile":"wrong","profile":"again"}'), "provenance JSON"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                compare_research_metrics(**(args | {"candidate": invalid}))
