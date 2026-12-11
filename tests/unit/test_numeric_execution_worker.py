"""Validate numeric evaluator transport and signed launch provenance without live operations."""

from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.evaluation.numeric_execution_worker import work_numeric_evaluation
from research.evaluation.research_metrics import ResearchMetricSpec, protected_cohort_sha256
from research.experiments.research_environment import DatasetHandle, ResearchEnvironment
from research.experiments.research_python import RESEARCH_PYTHON_PROFILE, research_python_packet
from research.experiments.sandbox import ExecutionReceipt, Output
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint


class NumericExecutionWorkerTests(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.image = "sha256:" + "a" * 64
        self.contents = b'{"features":[1,2]}'
        self.dataset = DatasetHandle(
            self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(), sha256(self.contents).hexdigest(),
            "c" * 64, len(self.contents), "application/json", "development_features",
        )
        self.environment = ResearchEnvironment(
            self.scope.workspace_id, self.scope.project_id, "docker.io/library/python@" + self.image, datasets=(self.dataset,),
        )
        samples, labels = ["sample-1", "sample-2"], [1, 2]
        self.claim = {
            "id": str(uuid4()), "fence": 4, "execution_profile": RESEARCH_PYTHON_PROFILE,
            "image_digest": self.image, "runtime_version": "0.8.4",
            "environment": self.environment.provenance(), "environment_sha256": self.environment.environment_sha256,
            "input_sha256": self.dataset.content_sha256, "public_input": self.contents,
            "dataset_id": str(self.dataset.dataset_id), "dataset_version_id": str(self.dataset.version_id),
            "input_schema_sha256": self.dataset.schema_sha256,
            "metric": "mae", "k": None, "sample_ids": samples, "protected_labels": labels,
            "public_candidate_ids": None, "protected_cohort_sha256": protected_cohort_sha256(
                spec=ResearchMetricSpec("mae"), input_sha256=self.dataset.content_sha256,
                sample_ids=samples, protected_labels=labels,
            ),
            "pair": {},
        }
        for name, line, predicts, pin in (
            ("baseline", "raise AssertionError('Never executed by evaluator')", [0, 0], "c"),
            ("candidate", "raise AssertionError('Also not executed')", [1, 2], "d"),
        ):
            workspace = ExperimentalWorkspace.model_validate({
                "entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": line}],
                "metric": "MAE", "baseline": "fixed prediction", "acceptance_criterion": "lower error",
                "representative_inputs": "approved features",
            }).manifest()
            version = workspace["version_sha256"]
            _, proof = research_python_packet(
                workspace, expected_version=version, environment=self.environment,
                approved_environment_sha256=self.environment.environment_sha256, input_bytes=self.contents,
                dataset_id=self.dataset.dataset_id, version_id=self.dataset.version_id, schema_sha256=self.dataset.schema_sha256,
            )
            approval = {
                "contract_sha256": pin * 64, "execution_adapter": RESEARCH_PYTHON_PROFILE,
                "evaluator_adapter": "numeric-metrics", "image_digest": self.image, "runtime_version": "0.8.4",
                "workspace_manifest_sha256": fingerprint(workspace), "environment_sha256": self.environment.environment_sha256,
                "max_seconds": 40, "max_memory_mib": 256, "max_disk_mib": 128, "max_cpus": 1, "max_output_bytes": 4096,
            }
            self.claim[name] = workspace
            self.claim[f"{name}_profile"] = approval
            self.claim[f"{name}_version"] = version
            self.set_receipt(name, ExecutionReceipt(
                "0.8.4", self.image, 0, Output.capture(json.dumps(predicts).encode()), Output.capture(b""),
                Output.capture(json.dumps(proof | {"contract_sha256": pin * 64, "command_wall_ns": 1500}).encode()),
                None, None, None,
            ).serialize())
        self.transport = Mock()
        self.transport.claim_evaluation.return_value = self.claim
        self.transport.evaluation_active.return_value = True
        self.transport.finish_evaluation.return_value = True

    def set_receipt(self, name, receipt):
        self.claim["pair"][name] = receipt
        self.claim[f"{name}_receipt_sha256"] = fingerprint(receipt)

    def run_worker(self, **changes):
        return work_numeric_evaluation(
            self.transport, **(dict(scope=self.scope, worker_id="private", python_image_digest=self.image) | changes),
        )

    def test_claim_computes_aggregate_score_and_never_executes_candidate(self):
        self.assertTrue(self.run_worker())
        self.transport.claim_evaluation.assert_called_once_with("private")
        self.transport.evaluation_active.assert_called_once_with(self.transport.finish_evaluation.call_args.args[0], "private", 4)
        actual = self.transport.finish_evaluation.call_args.kwargs["scores"]
        self.assertEqual((actual.metric, actual.samples, actual.baseline_score, actual.candidate_score), ("mae", 2, 1.5, 0.0))
        self.assertEqual(actual.improvement, 1.5)
        self.assertEqual(actual.candidate_receipt_sha256, self.claim["candidate_receipt_sha256"])

    def test_unapproved_image_or_stale_lease_prevents_scoring(self):
        with self.assertRaises(ValueError):
            self.run_worker(python_image_digest="unpinned")
        self.transport.claim_evaluation.assert_not_called()
        self.transport.evaluation_active.return_value = False
        self.assertTrue(self.run_worker())
        self.transport.finish_evaluation.assert_not_called()

    def test_tampered_durable_receipt_still_cannot_forge_launch_proof(self):
        original = self.claim["pair"]["candidate"]
        proof = json.loads(original["artifact"]["text"])
        for changed in (
            {"command_wall_ns": True}, {"command_wall_ns": 40_000_000_001},
            {"contract_sha256": "e" * 64}, {"unexpected_evidence": "made up"},
        ):
            with self.subTest(changes=changed):
                forged = dict(original)
                capture = Output.capture(json.dumps(proof | changed).encode())
                forged["artifact"] = {"text": capture.text, "sha256": capture.sha256, "size_bytes": capture.size_bytes}
                self.set_receipt("candidate", forged)
                self.transport.finish_evaluation.reset_mock()
                self.assertTrue(self.run_worker())
                self.assertEqual(self.transport.finish_evaluation.call_args.kwargs, {
                    "error": "restricted_evaluation_rejected_inputs",
                })

    def test_protected_targets_cannot_be_replaced_in_place(self):
        self.claim["protected_labels"] = [9, 9]
        self.assertTrue(self.run_worker())
        self.assertEqual(self.transport.finish_evaluation.call_args.kwargs, {"error": "restricted_evaluation_rejected_inputs"})

    def test_empty_queue_writes_nothing(self):
        self.transport.claim_evaluation.return_value = None
        self.assertFalse(self.run_worker())
        self.transport.finish_evaluation.assert_not_called()
