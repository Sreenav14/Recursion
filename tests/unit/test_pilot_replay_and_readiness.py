from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from uuid import uuid4

from benchmarks.intelligence_v1.freeze import canonical, retrieval
from research.api.object_storage import ObjectRef
from research.development.pilot_replay_store import OwnerPilotReplayStore
from research.evaluation import architecture_ret01_readiness as ret
from research.intelligence.litellm_adapter import LiteLLMRequestError, LiteLLMResearchModels
from research.intelligence.rejected_output_replay import (
    capture_rejected_response, record_rejection, replay_rejection,
)
from research.kernel import Scope
from research.orchestration.architecture_benchmark_arms import BenchmarkForecastArtifact, BenchmarkReview


class ReplayTests(TestCase):
    def capture(self, raw, contract=BenchmarkReview):
        parse = LiteLLMResearchModels._parse
        entries = []
        with capture_rejected_response(entries.append):
            try:
                parse(raw, contract)
            except LiteLLMRequestError as err:
                record_rejection(raw, contract, err, parse)
            else:
                self.fail("expected the real validator to reject")
        self.assertEqual(len(entries), 1)
        return entries[0]

    def test_schema_replay_discloses_no_model_values_or_unknown_keys(self):
        row = self.capture('{"sensitive_name":"SECRET_KEY=private-value"}')
        self.assertNotIn("private-value", str(row))
        self.assertNotIn("sensitive_name", str(row))
        self.assertTrue(replay_rejection(row, BenchmarkReview, LiteLLMResearchModels._parse))
        with self.assertRaises(ValueError):
            replay_rejection(row, BenchmarkForecastArtifact, LiteLLMResearchModels._parse)

    def test_conditional_schema_replay_retains_authored_literal_only(self):
        row = self.capture('{"action":"stop","source":"private contents","method_and_failure_modes":"also private"}',
                           BenchmarkForecastArtifact)
        self.assertNotIn("private", str(row))
        self.assertTrue(replay_rejection(row, BenchmarkForecastArtifact, LiteLLMResearchModels._parse))

    def test_malformed_replay_or_safe_metadata_only(self):
        parse = LiteLLMResearchModels._parse
        row = self.capture("secret malformed body")
        self.assertTrue(replay_rejection(row, BenchmarkReview, parse))
        row = self.capture('{"memo": "sensitive", }')
        self.assertIsNone(row["sanitized_replay"])
        self.assertGreater(row["json_position"]["position"], 0)
        self.assertNotIn("sensitive", str(row))
        huge = self.capture('{"unknown":"' + "very-secret" * 4_000 + '"}')
        self.assertIsNone(huge["sanitized_replay"])
        self.assertNotIn("very-secret", str(huge))

    def test_adapter_records_usage_and_scoped_replay_only_for_rejection(self):
        from tests.unit.test_litellm_adapter import FakeCompletion, make_models, object_response
        from research.intelligence.gateway import GatewayRequest

        request = GatewayRequest(kind="plan", structured_input='{"task":"public"}',
                                 structured_contract=BenchmarkReview, max_output_tokens=100)
        completion = FakeCompletion(object_response('{"private-field":"token-material"}'))
        models = make_models(completion)
        entries = []
        with capture_rejected_response(entries.append):
            with models.ledger.capture() as usage, self.assertRaises(LiteLLMRequestError):
                models.structured_with_usage(request)
            self.assertEqual(len(usage), 1)
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(completion.calls), 1)
        self.assertNotIn("token-material", str(entries))
        self.assertTrue(replay_rejection(entries[0], BenchmarkReview, LiteLLMResearchModels._parse))
        with self.assertRaises(LiteLLMRequestError):
            models.structured_with_usage(request)
        self.assertEqual(len(entries), 1)

    @skipUnless(os.name == "nt" and Path(".local").is_dir(), "requires the scoped Windows owner workspace")
    def test_owner_encryption_readback_and_expiry(self):
        with TemporaryDirectory(dir=Path(".local")) as folder:
            (Path(folder) / ".local").mkdir()
            store = OwnerPilotReplayStore(folder)
            op = str(uuid4()) + ":" + "a" * 48
            row = self.capture('{"unapproved":"SECRET"}')
            self.assertTrue(store.write(op, row))
            [path] = tuple(store.path.iterdir())
            self.assertNotIn(b"diagnostics", path.read_bytes())
            self.assertEqual(store.read(op), row)
            with self.assertRaises(FileExistsError):
                store.write(op, row)
            expired = time() - 8*24*60*60
            os.utime(path, (expired, expired))
            self.assertEqual(store.prune(), 0)
            self.assertFalse(path.exists())


class Ret01EvaluatorReadinessTests(TestCase):
    def test_exact_projection_includes_features_only_and_pin_mismatch_stops(self):
        public, cases = next(retrieval())
        public_bytes, case_bytes = canonical(public), canonical(cases)
        scope = Scope.parse(uuid4(), uuid4())
        prefix = f"architecture-pilot/{scope.workspace_id}/{scope.project_id}/RET-01"

        class Store:
            def __init__(self, content):
                self.content = content

            def copy_verified(self, _, sink, *, max_bytes):
                if len(self.content) > max_bytes:
                    raise ValueError("Exceeded test cap")
                sink.write(self.content)

        public_ref = ObjectRef("ar-sources", f"{prefix}/public/{ret.PUBLIC}", "test-public",
                               ret.PUBLIC, len(public_bytes))
        case_ref = ObjectRef("ar-benchmarks", f"{prefix}/evaluator/{ret.CASES}", "test-cases",
                             ret.CASES, len(case_bytes))
        args = dict(scope=scope, public_ref=public_ref, case_ref=case_ref,
                    public_store=Store(public_bytes), case_store=Store(case_bytes))
        features, checksum = ret.project_ret01_runner_features(**args)
        self.assertEqual(sha256(features).hexdigest(), checksum)
        projected = json.loads(features)
        self.assertEqual(set(projected), {"queries", "documents", "task"})
        self.assertEqual(set(projected["queries"]), ret.QUERY_IDS)
        self.assertEqual(len(projected["documents"]), 18)
        for value in (b"relevant_ids", b"baseline_ranking", b"development_labels", b"baseline_value"):
            self.assertNotIn(value, features)
        with self.assertRaises(PermissionError):
            ret.project_ret01_runner_features(**(args | {"scope": Scope.parse(uuid4(), uuid4())}))
        with self.assertRaises(PermissionError):
            ret.project_ret01_runner_features(**(args | {"case_store": args["public_store"]}))
        with self.assertRaises(ValueError):
            ret.project_ret01_runner_features(**(args | {"case_store": Store(case_bytes + b" ")}))
        with self.assertRaises(PermissionError):
            ret.require_ret01_trusted_counter()
