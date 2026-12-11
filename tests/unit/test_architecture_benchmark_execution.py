"""Test the public projection and sealed runner envelope without running a guest."""

import json
from hashlib import sha256
from io import BytesIO
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.experiments.architecture_benchmark_execution import (
    FORECAST_PILOT_BUDGET, decode_forecast_pilot_predictions, forecast_pilot_guest_input, run_forecast_pilot,
)
from research.experiments.microsandbox_local import MicrosandboxLocal
from research.experiments.object_research_runner import ObjectGuestResult
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint


def dossier(task="FOR-01"):
    value = {
        "task": task, "version": "recursion-intelligence-pilot-v1", "kind": "forecasting",
        "objective": "Forecast the temporal series",
        "observations": [{"t": index, "y": index + 0.25} for index in range(72)],
        "development": [{"origin": 36, "target": [123456789]}],
        "common_policy": {"max_guest_wall_seconds": 15},
    }
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


class ForecastPilotProjectionTests(TestCase):
    def test_only_exact_pre_origin_histories_enter_guest(self):
        public = dossier()
        payload = json.loads(forecast_pilot_guest_input(sha256(public).hexdigest(), public))
        self.assertEqual(payload, {"task": "FOR-01", "origins": [
            {"origin": 72, "horizon": 24, "history": [index + 0.25 for index in range(72)]},
        ]})
        with self.assertRaises(ValueError):
            forecast_pilot_guest_input("a" * 64, public)

    def test_predictions_must_be_bounded_numeric_exact_origin_and_count(self):
        good = b'{"72":' + json.dumps(list(range(24))).encode() + b'}'
        self.assertEqual(decode_forecast_pilot_predictions(good), {"72": list(range(24))})
        for bad in (b'{"72":[1]}', b'{"72":[NaN]}', b'{"72":[1],"72":[2]}', b'{"74":[]}', b'{"score":0}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decode_forecast_pilot_predictions(bad)


class ForecastPilotRunnerTests(IsolatedAsyncioTestCase):
    async def test_one_native_handoff_and_digest_bound_receipt(self):
        public = dossier()
        scope = Scope.parse(uuid4(), uuid4())
        attempt = uuid4()
        provider = MicrosandboxLocal.__new__(MicrosandboxLocal)
        provider.python_image_ready = AsyncMock(return_value=True)
        manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": "raise RuntimeError()"}],
            "metric": "MAE", "baseline": "seasonal", "acceptance_criterion": "forecast lower error",
            "representative_inputs": "Only past observations",
        }).manifest()
        pred = b'{"72":'+json.dumps(list(range(24))).encode()+b'}'

        async def isolated_guest(actual, store, **request):
            self.assertIs(actual, provider)
            self.assertEqual(request["attempt"], attempt)
            self.assertEqual(request["environment"].resources, FORECAST_PILOT_BUDGET)
            self.assertTrue(request["active"]() and request["approved"]())
            with BytesIO() as sink:
                store.copy_verified(request["dataset_ref"], sink, max_bytes=8192)
                self.assertNotIn(b"target", sink.getvalue())
            digest = sha256(pred).hexdigest()
            key = f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt}/predictions/{digest}"
            with BytesIO(pred) as spool:
                version = store.put_stream("ar-artifacts", key, spool, size_bytes=len(pred), sha256=digest)
            environment = request["environment"]
            input_digest = fingerprint({"schema": "object-research-input-v1",
                                        "datasets": [dataset.canonical() for dataset in environment.datasets]})
            return ObjectGuestResult(request["version_sha256"], environment.environment_sha256, input_digest,
                                     ObjectRef("ar-artifacts", key, version, digest, len(pred)), None,
                                     17500, 0, sha256(b"").hexdigest(), {"memory_bytes": 45056})

        with patch("research.experiments.architecture_benchmark_execution.run_object_research",
                   side_effect=isolated_guest) as execute:
            result = await run_forecast_pilot(
                provider, scope=scope, attempt_id=attempt, manifest=manifest, expected_version=manifest["version_sha256"],
                public_sha256=sha256(public).hexdigest(), public_bytes=public,
                image_ref="docker.io/library/python@sha256:" + "1" * 64, active=lambda: True,
                approved=lambda: True, host_ready=lambda _: True,
            )
        execute.assert_awaited_once()
        self.assertEqual(result.prediction_bytes, pred)
        self.assertEqual(result.receipt["predictions_sha256"], sha256(pred).hexdigest())
        self.assertEqual(result.receipt["command_wall_ns"], 17500)
        self.assertEqual(result.receipt["guest_wall_limit_seconds"], 15)
        self.assertTrue(result.receipt["cleanup_verified"])
        self.assertEqual(result.receipt["receipt_sha256"],
                         fingerprint({key: value for key, value in result.receipt.items() if key != "receipt_sha256"}))


class ForecastPilotTaskBindingTests(TestCase):
    def test_for03_requires_its_approved_pin_and_does_not_accept_for01(self):
        raw = dossier("FOR-03")
        digest = sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "preregistered FOR-03"):
            forecast_pilot_guest_input(digest, raw, task="FOR-03")
        with patch("research.experiments.architecture_benchmark_execution.FOR_03_PUBLIC_SHA256", digest):
            actual = forecast_pilot_guest_input(digest, raw, task="FOR-03")
            expected = json.dumps({
                "task": "FOR-03", "origins": [{"origin": 72, "horizon": 24,
                                               "history": [index + 0.25 for index in range(72)]}],
            }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
            self.assertEqual(actual, expected)
            self.assertNotIn(b"target", actual)
            self.assertFalse(actual.endswith(b"\n"))
            with self.assertRaises(ValueError):
                forecast_pilot_guest_input(digest, dossier("FOR-01"), task="FOR-03")
            with self.assertRaises(ValueError):
                forecast_pilot_guest_input(digest, raw, task="FOR-01")

    def test_for02_does_not_enter_numeric_execution(self):
        raw = dossier("FOR-02")
        with self.assertRaisesRegex(ValueError, "Only the preregistered"):
            forecast_pilot_guest_input(sha256(raw).hexdigest(), raw, task="FOR-02")
