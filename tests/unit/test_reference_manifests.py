"""References use only pinned training data and emit evaluator-compatible predictions."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from research.evaluation.movie_ranking import synthetic_bundle
from research.evaluation.noaa_monthly_co import package_monthly_observations
from research.evaluation.noaa_monthly_co2 import SOURCE as MONTHLY_SOURCE
from research.evaluation.reference_manifests import (
    PERSISTENCE, POPULARITY, SEASONAL_LAG, propose_development_reference, reference_manifest_from_pins,
)
from research.evaluation.research_metrics import ResearchMetricSpec
from research.evaluation.scalar_reference_proposal import scalar_reference_feature_schema
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import fingerprint


def _feature_bytes(features):
    return json.dumps(features, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _propose(bundle, method, metric, period=None):
    data = _feature_bytes(bundle["features"])
    return propose_development_reference(feature_bytes=data, feature_schema=bundle["feature_schema"],
                                        feature_sha256=sha256(data).hexdigest(), method=method,
                                        metric=metric, period=period)


def _predictions(proposal, features):
    manifest = json.loads(proposal.manifest_bytes)
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=proposal.workspace_version_sha256)
    namespace = {"__name__": "baseline"}
    exec(workspace.files[0].content, namespace)
    return namespace["predict"](_feature_bytes(features))


class ReferenceManifestTests(unittest.TestCase):
    def test_explicit_variable_lag_is_selected_without_dataset_specific_default(self):
        from research.evaluation.baseline_intent import generated_reference_intent
        from research.evaluation.reference_manifests import SEASONAL_LAG

        for period in (1, 6, 12, 24, 120):
            with self.subTest(period=period):
                self.assertEqual(generated_reference_intent(
                    f"Compare against a {period}-month seasonal lag on the frozen observations.",
                    ranking=False), (SEASONAL_LAG, period))
        for period in (0, 121, 500):
            self.assertIsNone(generated_reference_intent(
                f"Compare against a {period}-month seasonal lag.", ranking=False))
        self.assertIsNone(generated_reference_intent(
            "Compare against a 6-month seasonal lag or persistence.", ranking=False))


    def monthly_bundle(self):
        observations = {2020 * 12 + i: 400.0 + i for i in range(48)}
        return json.loads(package_monthly_observations(b"test", observations, source=MONTHLY_SOURCE))

    def test_monthly_references_use_exact_training_observations(self):
        bundle = self.monthly_bundle()
        metric = ResearchMetricSpec("rmse")
        training = bundle["features"]["training"]
        observations = {row["features"][0]: row["target"] for row in training}
        development = bundle["features"]["development"]
        for method, period, expected in (
            (PERSISTENCE, None, [observations[max(observations)]] * len(development)),
            (SEASONAL_LAG, 12, [observations[row["features"][0] - 12] for row in development]),
            (SEASONAL_LAG, 24, [observations[row["features"][0] - 24] for row in development]),
        ):
            with self.subTest(method=method, period=period):
                proposal = _propose(bundle, method, metric, period)
                self.assertEqual(expected, _predictions(proposal, bundle["features"]))
                self.assertEqual(proposal, reference_manifest_from_pins(
                    method=method, feature_sha256=proposal.feature_sha256, training_sha256=proposal.training_sha256,
                    metric=metric, period=period,
                ))

    def test_seasonal_does_not_substitute_persistence_or_another_period(self):
        bundle = self.monthly_bundle()
        training = bundle["features"]["training"]
        training.pop()
        bundle["feature_schema"] = scalar_reference_feature_schema(fingerprint(training))
        with self.assertRaisesRegex(ValueError, "exact seasonal lag"):
            _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"), 12)
        _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"), 24)
        with self.assertRaisesRegex(ValueError, "exact supported month lag"):
            _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"))

    def test_monthly_training_cannot_include_future_targets(self):
        bundle = self.monthly_bundle()
        data = bundle["features"]
        data["training"].append(data["development"].pop() | {"target": 1})
        bundle["feature_schema"] = scalar_reference_feature_schema(fingerprint(data["training"]))
        with self.assertRaisesRegex(ValueError, "all precede"):
            _propose(bundle, PERSISTENCE, ResearchMetricSpec("mae"))

    def test_popularity_uses_frozen_training_counts_and_per_query_allowlist(self):
        bundle = json.loads(synthetic_bundle())
        metric = ResearchMetricSpec("ndcg_at_k", 3)
        proposal = _propose(bundle, POPULARITY, metric)
        features = bundle["features"]
        counts = Counter(str(row[1]) for row in features["training"])
        expected = [sorted(row["candidate_ids"], key=lambda item: (-counts[item], int(item)))[:3]
                    for row in features["development"]]
        self.assertEqual(expected, _predictions(proposal, features))
        self.assertEqual(proposal, reference_manifest_from_pins(
            method=POPULARITY, feature_sha256=proposal.feature_sha256,
            training_sha256=proposal.training_sha256, metric=metric,
        ))
        changed_metric = _propose(bundle, POPULARITY, ResearchMetricSpec("ndcg_at_k", 4))
        self.assertNotEqual(changed_metric.manifest_sha256, proposal.manifest_sha256)
        with self.assertRaisesRegex(ValueError, "Unexpected development feature input"):
            _predictions(proposal, features | {"origin": "changed"})

    def test_popularity_rejects_labels_and_short_candidate_sets(self):
        bundle = json.loads(synthetic_bundle())
        query = bundle["features"]["development"][0]
        original = query["candidate_ids"]
        query["candidate_ids"] = original[:1]
        with self.assertRaisesRegex(ValueError, "requested cutoff"):
            _propose(bundle, POPULARITY, ResearchMetricSpec("recall_at_k", 2))
        query["candidate_ids"] = original
        query["target"] = {original[0]: 1}
        bundle["features"]["development"] = [query]
        with self.assertRaisesRegex(ValueError, "unlabeled query"):
            _propose(bundle, POPULARITY, ResearchMetricSpec("recall_at_k", 2))
