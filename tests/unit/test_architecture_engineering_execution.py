"""Check the ENG-01 feature boundary and deliberate instrumentation gate offline."""

from hashlib import sha256
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from research.experiments import architecture_engineering_execution as eng


def _fixture():
    dossier = (json.dumps({
        "task": "ENG-01", "version": "recursion-intelligence-pilot-v1", "kind": "repository_engineering",
        "objective": "Synthetic target-free projection check",
        "common_policy": {"wall_seconds": 15, "max_field_reads_per_workload": 12_000},
    }, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    cases = [[{"tag": "\u00e9", "units": -2}, {"tag": "e\u0301", "units": 0}], [], [], []]
    descriptor = {"size": 1200, "distinct_tags": 600,
                  "order": "tag-{j mod 600:03d}", "units": "(j mod 7)-3"}
    return dossier, cases, descriptor


class EngineeringFeatureTests(TestCase):
    def test_canonical_projection_preserves_case_sensitive_unicode_raw_rows_only(self):
        public, cases, workload = _fixture()
        digest = sha256(public).hexdigest()
        with patch.object(eng, "PUBLIC_SHA256", digest):
            actual = eng.engineering_pilot_guest_input(digest, public, cases=cases, workload=workload)
        expected = json.dumps({"task": "ENG-01", "cases": cases, "workload": workload},
                              sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
        self.assertEqual(actual, expected)
        self.assertNotIn(b"expected", actual)
        self.assertNotIn(b"qrels", actual)
        self.assertFalse(actual.endswith(b"\n"))

    def test_wrong_pin_expected_fields_and_workload_edits_are_rejected(self):
        public, cases, workload = _fixture()
        digest = sha256(public).hexdigest()
        with self.assertRaisesRegex(ValueError, "preregistered"):
            eng.engineering_pilot_guest_input(digest, public, cases=cases, workload=workload)
        with patch.object(eng, "PUBLIC_SHA256", digest):
            for bad in (
                [[{"tag": "ok", "units": 0, "expected": 1}], [], [], []],
                [[{"tag": "ok", "units": True}], [], [], []],
            ):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "frozen row contract"):
                    eng.engineering_pilot_guest_input(digest, public, cases=bad, workload=workload)
            with self.assertRaisesRegex(ValueError, "frozen workload"):
                eng.engineering_pilot_guest_input(digest, public, cases=cases, workload=workload | {"size": 100})

    def test_existing_empirical_budget_and_read_gate_unchanged(self):
        self.assertEqual((eng.FORECAST_PILOT_BUDGET.wall_seconds, eng.FORECAST_PILOT_BUDGET.max_prediction_bytes),
                         (15, 4096))
        self.assertEqual(eng.MAX_WORKLOAD_FIELD_READS, 12_000)


class EngineeringLaunchGateTests(IsolatedAsyncioTestCase):
    async def test_unverified_counter_stops_before_candidate_or_provider(self):
        provider = Mock()
        active, approved, host_ready = Mock(return_value=True), Mock(return_value=True), Mock(return_value=True)
        with self.assertRaises(eng.EngineeringInstrumentationUnavailable) as caught:
            await eng.run_engineering_pilot(
                provider, scope=None, attempt_id=None, manifest={}, expected_version=None,
                public_sha256=None, public_bytes=None, cases=[], workload={}, image_ref=None,
                active=active, approved=approved, host_ready=host_ready,
            )
        self.assertEqual(caught.exception.code, "eng01_field_read_instrumentation_unverified")
        for gate in (active, approved, host_ready):
            gate.assert_not_called()
        self.assertEqual(provider.mock_calls, [])
