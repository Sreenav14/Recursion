"""Fenced object-result handoff checks without a database or MinIO."""

from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import RFC_4122, UUID, uuid4

from research.api.object_storage import ObjectRef
from research.evaluation.object_research_metrics import object_input_sha256
from research.evaluation.research_metrics import ResearchMetricResult
from research.experiments.object_research_runner import ObjectGuestResult
from research.experiments.research_environment import MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget
from research.experiments.restricted_candidate import RestrictedCandidateApproval
from research.kernel import Scope
from research.persistence.object_result_transport import (
    OBJECT_EXECUTION_PROFILE, ObjectResultTransport, _expected_attempt, decode_object_metric_lane,
)


class ObjectResultTransportTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.comparison, self.job = (uuid4() for _ in range(3))
        w, p = self.scope.workspace_id, self.scope.project_id
        dataset = ObjectDatasetHandle(w, p, uuid4(), uuid4(), "a"*64, "b"*64, 5000, "application/json",
                                      "development_features")
        budget = ResearchResourceBudget(1, 256*MIB, 128*MIB, 35, 8, 4, 128*MIB, 64, 32, MIB, MIB,
                                        128*1024, 0, 0, 0, 4096, 250, 1400, MIB)
        self.env = ResearchEnvironment(w, p, "docker.io/library/python@sha256:" + "1"*64, budget, datasets=(dataset,))
        self.lease = {"plan_id": str(self.plan), "comparison_id": str(self.comparison),
                      "environment": self.env.provenance(), "environment_sha256": self.env.environment_sha256,
                      "input_sha256": object_input_sha256(self.env), "runtime_version": "0.8.4",
                      "image_digest": self.env.image_digest, "baseline_version": "c"*64, "candidate_version": "d"*64}
        self.results = {}
        for index, lane in enumerate(("baseline", "candidate")):
            attempt = _expected_attempt(self.scope, self.plan, self.comparison, lane)
            self.lease[f"{lane}_attempt_id"] = str(attempt)
            content = f"[{index}]".encode()
            digest = sha256(content).hexdigest()
            ref = ObjectRef("ar-artifacts", f"research-results/{w}/{p}/{attempt}/predictions/{digest}",
                            f"version-{lane}", digest, len(content))
            self.results[lane] = ObjectGuestResult(self.lease[f"{lane}_version"], self.env.environment_sha256,
                self.lease["input_sha256"], ref, None, 1000, 0, sha256(b"").hexdigest(), {})
        self.transport = ObjectResultTransport(None, self.scope)
        self.cursor = Mock()
        starter = patch.object(self.transport, "_transaction", return_value=nullcontext(self.cursor))
        self.transaction = starter.start()
        self.addCleanup(starter.stop)

    def test_handoff_records_only_exact_versions_under_active_fence(self):
        self.cursor.fetchone.side_effect = [(self.lease,), (True,)]
        self.assertTrue(self.transport.handoff_results(self.job, "native", 4, results=self.results))
        self.transaction.assert_called_once_with(evaluating=False)
        _, args = self.cursor.execute.call_args.args
        self.assertEqual(args[:6], (self.scope.workspace_id, self.scope.project_id, self.job, "native", 4, False))
        import json
        payload = json.loads(args[6])
        for lane in ("baseline", "candidate"):
            raw = payload["pair"][lane]
            self.assertEqual(raw["predictions"]["version_id"], f"version-{lane}")
            self.assertEqual(decode_object_metric_lane(raw, self.scope).receipt_sha256, payload[f"{lane}_receipt_sha256"])
        self.assertFalse(set(payload) & {"labels", "qrels", "predictions", "protected_cases"})

    def test_lost_fence_never_publishes_results(self):
        self.cursor.fetchone.return_value = (None,)
        self.assertFalse(self.transport.handoff_results(self.job, "old-owner", 2, results=self.results))
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_wrong_object_key_is_not_published(self):
        self.cursor.fetchone.return_value = (self.lease,)
        bad = replace(self.results["candidate"], prediction_ref=replace(
            self.results["candidate"].prediction_ref, key=self.results["baseline"].prediction_ref.key,
        ))
        with self.assertRaises(PermissionError):
            self.transport.handoff_results(self.job, "native", 4, results=self.results | {"candidate": bad})
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_native_claim_rejects_protected_object_reference_before_processing(self):
        self.cursor.fetchone.side_effect = [(True,), ({"execution_profile": OBJECT_EXECUTION_PROFILE, "case_object": {}},)]
        with patch.object(self.transport, "_native_busy", return_value=False), self.assertRaises(PermissionError):
            self.transport.claim_execution("native")

    def test_evaluator_posts_aggregate_only_and_uses_separate_role(self):
        receipt = ResearchMetricResult("mae", None, "minimize", 240, 0.7, 0.6, -0.1, 0.1, "a"*64, "b"*64)
        self.cursor.fetchone.return_value = (True,)
        self.assertTrue(self.transport.finish_evaluation(self.job, "evaluator", 2, scores=receipt))
        self.transaction.assert_called_once_with(evaluating=True)
        public = self.cursor.execute.call_args.args[1][6]
        for field in ('"improvement"', '"predictions"', '"case_object"', '"protected_labels"'):
            self.assertNotIn(field, public)

    def test_cleanup_attempt_ids_match_existing_profile_namespace(self):
        approval = RestrictedCandidateApproval(
            self.scope, self.plan, self.comparison, "a"*64, "b"*64, (), "c"*64,
            "0.8.4", self.env.image_digest, OBJECT_EXECUTION_PROFILE,
        )
        for lane in ("baseline", "candidate"):
            self.assertEqual(str(approval.attempt_id(lane)), self.lease[f"{lane}_attempt_id"])


    def test_v2_attempt_id_uses_portable_fixed_sha256_uuid8_vector(self):
        scope = Scope.parse(UUID(int=1), UUID(int=2))
        baseline = _expected_attempt(scope, UUID(int=3), UUID(int=4), "baseline")
        candidate = _expected_attempt(scope, UUID(int=3), UUID(int=4), "candidate")
        self.assertEqual(str(baseline), "f446bfc4-307a-834e-acd2-3af08868a7e5")
        self.assertEqual((baseline.version, baseline.variant), (8, RFC_4122))
        self.assertNotEqual(baseline, candidate)
