from dataclasses import replace
from hashlib import sha256
import json
from unittest import TestCase
from uuid import uuid4

from pydantic import ValidationError

from research.evaluation.research_metrics import ResearchMetricSpec
from research.evaluation.scalar_reference_proposal import (
    SCALAR_REFERENCE_FORMAT, ScalarReferenceAttestation, propose_scalar_reference,
    scalar_reference_attestation_from_pins, scalar_reference_feature_schema, scalar_reference_manifest_from_pins,
)
from research.experiments.research_environment import ObjectDatasetHandle
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


class ScalarReferenceProposalTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.training = [
            {"sample_id": "fixture-first-training-sample", "features": [1, 2], "target": 1},
            {"sample_id": "fixture-second-training-sample", "features": [4, 5], "target": 2},
            {"sample_id": "fixture-third-training-sample", "features": [7, 8], "target": 30},
        ]
        self.development = [
            {"sample_id": "fixture-first-unlabeled-sample", "features": [3, 4]},
            {"sample_id": "fixture-second-unlabeled-sample", "features": [6, 7]},
        ]
        self.body = encode({"training": self.training, "development": self.development})
        self.training_pin = fingerprint(self.training)
        self.feature = ObjectDatasetHandle(
            self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(), sha256(self.body).hexdigest(),
            fingerprint(scalar_reference_feature_schema(self.training_pin)), len(self.body),
            "application/json", "development_features",
        )

    def proposal(self, **changes):
        return propose_scalar_reference(**({
            "scope": self.scope, "feature": self.feature, "feature_bytes": self.body,
            "authorized_training_sha256": self.training_pin, "metric": ResearchMetricSpec("mae"),
        } | changes))

    def altered(self, *, training=None, development=None, raw=None):
        if raw is None:
            raw = encode({"training": self.training if training is None else training,
                          "development": self.development if development is None else development})
        return {
            "feature_bytes": raw,
            "feature": replace(self.feature, content_sha256=sha256(raw).hexdigest(), byte_count=len(raw)),
        }

    def test_median_and_mean_proposals_are_deterministic_executable_manifests(self):
        for metric, expected_method, output in (
            ("mae", "constant-training-median-v1", [2, 2]),
            ("rmse", "constant-training-mean-v1", [11.0, 11.0]),
        ):
            with self.subTest(metric=metric):
                result = self.proposal(metric=ResearchMetricSpec(metric))
                self.assertEqual(result, self.proposal(metric=ResearchMetricSpec(metric)))
                self.assertEqual((result.method, result.metric, result.training_count, result.development_count),
                                 (expected_method, metric, 3, 2))
                self.assertEqual(sha256(result.manifest_bytes).hexdigest(), result.manifest_sha256)
                self.assertNotIn(b"fixture-first-training-sample", result.manifest_bytes)
                self.assertNotIn(b"fixture-first-unlabeled-sample", result.manifest_bytes)
                manifest = json.loads(result.manifest_bytes)
                workspace = ExperimentalWorkspace.verify_manifest(
                    manifest, expected_version=result.workspace_version_sha256)
                # Execute only the fixed local test template, never external candidate code.
                scope = {"__name__": "reference_fixture"}
                exec(compile(workspace.files[0].content, "reference-fixture", "exec"), scope)
                self.assertEqual(scope["predict"](self.body), output)
                with self.assertRaisesRegex(ValueError, "Unexpected development"):
                    scope["predict"](self.body + b" ")

    def test_correct_feature_receipt_does_not_authorize_changed_training_targets(self):
        altered = [self.training[0] | {"target": 99}, *self.training[1:]]
        with self.assertRaisesRegex(PermissionError, "authorized training partition"):
            self.proposal(**self.altered(training=altered))
        with self.assertRaisesRegex(PermissionError, "separate authorized training pin"):
            self.proposal(authorized_training_sha256=None)

    def test_rejects_declared_targets_in_development_and_duplicate_ids(self):
        forbidden = (
            [self.development[0] | {"target": 1}],
            [self.development[0] | {"sample_id": self.training[0]["sample_id"]}],
            [self.development[0], self.development[0]],
            [self.development[0] | {"holdout": 1}],
        )
        for case in forbidden:
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "unlabeled development"):
                self.proposal(**self.altered(development=case))

    def test_rejects_unbounded_nonnumeric_and_ambiguous_shape(self):
        examples = (
            {"features": [True, 2]}, {"target": True},
            {"target": 10**12 + 1}, {"features": [1, "unknown"]},
            {"features": [1]}, {"features": [1] * 65}, {"features": []}, {"target": None},
        )
        for change in examples:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.proposal(**self.altered(training=[self.training[0] | change, *self.training[1:]]))
        for raw in (b'{"training":[{"target":NaN}],"development":[{}]}',
                    b'{"training":[],"training":[{}],"development":[{}]}',
                    json.dumps({"training": self.training, "development": self.development}, indent=2).encode(),
                    b'{"rows":[1,2],"target":[30]}'):
            with self.subTest(raw=raw[:40]), self.assertRaises(ValueError):
                self.proposal(**self.altered(raw=raw))

    def test_requires_exact_scope_feature_schema_receipt_and_supported_metric(self):
        self.assertEqual(scalar_reference_feature_schema(self.training_pin),
                         {"format": SCALAR_REFERENCE_FORMAT, "training_sha256": self.training_pin})
        with self.assertRaises(PermissionError):
            self.proposal(scope=Scope.parse(self.scope.workspace_id, uuid4()))
        for field in ({"schema_sha256": "9" * 64}, {"media_type": "text/csv"}):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.proposal(feature=replace(self.feature, **field))
        with self.assertRaisesRegex(ValueError, "immutable input receipt"):
            self.proposal(feature_bytes=self.body + b" ")
        with self.assertRaisesRegex(ValueError, "MAE or RMSE"):
            self.proposal(metric=ResearchMetricSpec("ndcg_at_k", 5))

    def test_both_manifest_pins_can_be_replayed_without_data(self):
        projection = scalar_reference_attestation_from_pins(
            feature_sha256=self.feature.content_sha256, training_sha256=self.training_pin,
            training_count=len(self.training), development_count=len(self.development),
        )
        payload = projection.model_dump(mode="json")
        self.assertEqual(set(payload), {"format", "feature_sha256", "training_sha256", "training_count",
                                       "development_count", "mae", "rmse"})
        self.assertEqual((payload["format"], payload["training_count"], payload["development_count"]),
                         (SCALAR_REFERENCE_FORMAT, 3, 2))
        self.assertEqual(ScalarReferenceAttestation.model_validate(payload), projection)
        for metric in ("mae", "rmse"):
            with self.subTest(metric=metric):
                direct = self.proposal(metric=ResearchMetricSpec(metric))
                replay = scalar_reference_manifest_from_pins(
                    feature_sha256=payload["feature_sha256"], training_sha256=payload["training_sha256"],
                    metric=ResearchMetricSpec(metric),
                )
                self.assertEqual(replay.manifest_bytes, direct.manifest_bytes)
                self.assertEqual(payload[metric], {
                    "method": direct.method, "workspace_version_sha256": direct.workspace_version_sha256,
                    "manifest_sha256": direct.manifest_sha256,
                })
        self.assertNotIn("fixture-first", projection.model_dump_json())

    def test_pin_drift_and_invalid_partition_counts_fail_closed(self):
        projection = scalar_reference_attestation_from_pins(
            feature_sha256=self.feature.content_sha256, training_sha256=self.training_pin,
            training_count=len(self.training), development_count=len(self.development),
        ).model_dump(mode="json")
        for changed in ({"mae": projection["mae"] | {"manifest_sha256": "0" * 64}},
                        {"rmse": projection["mae"]}, {"feature_sha256": "1" * 64}, {"training_sha256": "2" * 64},
                        {"training_count": True}, {"training_count": 1}, {"development_count": 0}):
            with self.subTest(changed=changed), self.assertRaises(ValidationError):
                ScalarReferenceAttestation.model_validate(projection | changed)
        with self.assertRaisesRegex(ValueError, "partition digest"):
            scalar_reference_manifest_from_pins(feature_sha256=self.feature.content_sha256, training_sha256="missing",
                                                metric=ResearchMetricSpec("mae"))
