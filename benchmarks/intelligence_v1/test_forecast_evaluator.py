"""Deterministic evaluator boundary tests; not a model or live replay."""
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4
import json
import unittest

from benchmarks.intelligence_v1.freeze import assets
from research.api.object_storage import ObjectRef
from research.evaluation.architecture_forecast_evaluator import (
    EVALUATOR_SHA256, PUBLIC_SHA256, forecast_pilot_pins, public_forecast_guest_input, score_architecture_forecast_objects,
    score_forecast_prediction_bytes,
)
from research.experiments.architecture_benchmark_execution import forecast_pilot_guest_input
from research.kernel import Scope


class PilotForecastBoundaryTests(unittest.TestCase):
    def setUp(self):
        fixtures = assets()
        self.public = fixtures["public/FOR-01.json"]
        self.secret = fixtures["evaluator_only/FOR-01.json"]
        self.guest = public_forecast_guest_input(PUBLIC_SHA256, self.public)
        self.predictions = json.dumps({"72": json.loads(self.guest)["origins"][0]["history"][-12:] * 2}).encode()

    def score(self, predicted):
        return score_forecast_prediction_bytes(
            public_sha256=PUBLIC_SHA256, public_bytes=self.public, evaluator_sha256=EVALUATOR_SHA256,
            evaluator_bytes=self.secret, predictions_sha256=sha256(predicted).hexdigest(), predictions_bytes=predicted)

    def test_frozen_baseline_tie_does_not_pass(self):
        self.assertEqual(sha256(self.guest).hexdigest(), self.score(self.predictions)["workload_sha256"])
        [origin] = json.loads(self.guest)["origins"]
        self.assertEqual((origin["origin"], origin["horizon"], len(origin["history"])), (72, 24, 72))
        self.assertEqual(set(origin), {"origin", "history", "horizon"})
        result = self.score(self.predictions)
        self.assertEqual(result["metrics"]["samples"], 24)
        self.assertEqual(result["metrics"]["baseline"], result["metrics"]["candidate"])
        self.assertFalse(result["metrics"]["minimum_gain_met"])
        self.assertNotIn("target", result)
        self.assertNotIn("predictions", result)

    def test_for03_uses_the_same_past_only_workload_as_the_runner(self):
        # Read only the frozen public dossier here; FOR-03 remains unscored.
        from pathlib import Path
        payload = Path(".local/intelligence-pilot-v1-final/public/FOR-03.json")
        if not payload.is_file():
            self.skipTest("This checkout has no frozen local staging files")
        public = payload.read_bytes()
        public_sha, evaluator_sha = forecast_pilot_pins("FOR-03")
        self.assertNotEqual(evaluator_sha, EVALUATOR_SHA256)
        guest = public_forecast_guest_input(public_sha, public, task="FOR-03")
        self.assertEqual(guest, forecast_pilot_guest_input(public_sha, public, task="FOR-03"))
        self.assertEqual(json.loads(guest)["task"], "FOR-03")
        [origin] = json.loads(guest)["origins"]
        self.assertEqual(set(origin), {"origin", "horizon", "history"})
        self.assertEqual((origin["origin"], origin["horizon"], len(origin["history"])), (72, 24, 72))
        with self.assertRaises(ValueError):
            public_forecast_guest_input(PUBLIC_SHA256, self.public, task="FOR-03")
        with self.assertRaises(ValueError):
            public_forecast_guest_input(public_sha, public, task="FOR-02")

    def test_malformed_prediction_never_scores(self):
        for payload in (
            b'{"72":[0]}', b'{"72":[],"72":[]}', b'{"72":[NaN]}', b'{"72":[1e600]}', b" " * (64*1024+1),
            json.dumps({"72": [True] * 24}).encode(),
            json.dumps({"72": [0] * 24, "84": [0] * 24}).encode(),
        ):
            with self.subTest(payload=payload[:40]), self.assertRaises(ValueError):
                self.score(payload)

    def test_wrong_object_scope_or_role_fails_closed(self):
        workspace, project, attempt = uuid4(), uuid4(), uuid4()
        scope = Scope.parse(workspace, project)
        prefix = f"{workspace}/{project}"
        def ref(bucket, key, body):
            return ObjectRef(bucket, key, "exact-version", sha256(body).hexdigest(), len(body))
        class Reader:
            def __init__(self, value):
                self.value = value
            def copy_verified(self, ref, sink, *, max_bytes):
                sink.write(self.value)

        inputs = dict(scope=scope, attempt_id=attempt,
            public_ref=ref("ar-sources", f"architecture-pilot/{prefix}/FOR-01/public/{PUBLIC_SHA256}", self.public),
            evaluator_ref=ref("ar-benchmarks", f"architecture-pilot/{prefix}/FOR-01/evaluator/{EVALUATOR_SHA256}", self.secret),
            predictions_ref=ref("ar-artifacts",
                f"research-results/{prefix}/{attempt}/predictions/{sha256(self.predictions).hexdigest()}",
                self.predictions),
            public_store=Reader(self.public), case_store=Reader(self.secret), prediction_store=Reader(self.predictions))
        self.assertEqual(score_architecture_forecast_objects(**inputs)["attempt_id"], str(attempt))
        with self.assertRaises(PermissionError):
            score_architecture_forecast_objects(**(inputs | {"attempt_id": uuid4()}))
        with self.assertRaises(PermissionError):
            score_architecture_forecast_objects(**(inputs | {"case_store": inputs["prediction_store"]}))
        with self.assertRaises(PermissionError):
            score_architecture_forecast_objects(**(inputs | {"evaluator_ref":
                replace(inputs["evaluator_ref"], sha256="0"*64)}))


if __name__ == "__main__":
    unittest.main()

