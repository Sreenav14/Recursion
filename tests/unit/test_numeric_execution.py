"""Check numeric role separation and exact per-lane startup pins without a database."""

import unittest
from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from research.evaluation.research_metrics import ResearchMetricResult
from research.experiments.research_environment import DatasetHandle, ResearchEnvironment
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import fingerprint
from research.persistence.numeric_execution import NumericExecutions, NumericTransport, _check_workspaces


class NumericTransportTests(unittest.TestCase):
    def setUp(self):
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.cursor = Mock()
        self.transport = NumericTransport(None, self.scope)
        self.contents = b'{"features":[1,2]}'
        self.dataset = DatasetHandle(self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(),
                                     sha256(self.contents).hexdigest(), "c" * 64, len(self.contents),
                                     "application/json", "development_features")
        self.env = ResearchEnvironment(self.scope.workspace_id, self.scope.project_id,
                                       "docker.io/library/python@sha256:" + "a" * 64, datasets=(self.dataset,))
        self.transaction = patch.object(self.transport, "_transaction", return_value=nullcontext(self.cursor))
        self.open_transaction = self.transaction.start()
        self.addCleanup(self.transaction.stop)

    def _lane(self, source):
        manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": source}],
            "metric": "MAE", "baseline": "constant", "acceptance_criterion": "lower error",
            "representative_inputs": "approved features",
        }).manifest()
        profile = {"profile": "numeric-constant", "revision": 1, "contract_sha256": "f" * 64,
                   "execution_adapter": "research-python-v1", "evaluator_adapter": "numeric-metrics",
                   "runtime_version": "0.8.4", "image_digest": self.env.image_digest,
                   "environment_sha256": self.env.environment_sha256,
                   "workspace_manifest_sha256": fingerprint(manifest), "max_seconds": 40,
                   "max_memory_mib": 256, "max_disk_mib": 128, "max_cpus": 1, "max_output_bytes": 4096}
        return manifest, profile

    def _claim(self):
        baseline, baseline_profile = self._lane("print('[0,0]')")
        candidate, candidate_profile = self._lane("print('[1,1]')")
        return {"environment": self.env.provenance(), "environment_sha256": self.env.environment_sha256,
                "public_input": self.contents, "input_sha256": self.dataset.content_sha256,
                "dataset_id": str(self.dataset.dataset_id), "dataset_version_id": str(self.dataset.version_id),
                "input_schema_sha256": self.dataset.schema_sha256, "runtime_version": "0.8.4",
                "baseline": baseline, "candidate": candidate, "baseline_profile": baseline_profile,
                "candidate_profile": candidate_profile, "baseline_version": baseline["version_sha256"],
                "candidate_version": candidate["version_sha256"], "execution_profile": "research-python-v1"}

    def test_both_workspace_manifest_pins_and_same_input_are_verified(self):
        claim = self._claim()
        self.assertEqual(_check_workspaces(claim, self.scope), self.env)
        with self.assertRaises(PermissionError):
            _check_workspaces(claim | {"candidate_profile": claim["baseline_profile"]}, self.scope)
        with self.assertRaises(ValueError):
            _check_workspaces(claim | {"public_input": b'{"features":[9,9]}'}, self.scope)

    def test_native_claim_rejects_evaluator_only_data(self):
        self.cursor.fetchone.side_effect = [(True,), ({
            "execution_profile": "research-python-v1", "protected_labels": [1.0],
        },)]
        with patch.object(self.transport, "_native_busy", return_value=False), self.assertRaises(PermissionError):
            self.transport.claim_execution("native")
        self.open_transaction.assert_called_once_with(evaluating=False)

    def test_evaluator_write_uses_only_aggregate_and_receipt_pins(self):
        result = ResearchMetricResult("mae", None, "minimize", 2, 1.0, 0.5, -0.5, 0.5, "1" * 64, "2" * 64)
        with patch.object(self.transport, "_finish", return_value=True) as finish:
            self.assertTrue(self.transport.finish_evaluation(uuid4(), "evaluator", 2, scores=result))
        data = finish.call_args.args[3]
        self.assertEqual(set(data), {"metric", "k", "samples", "baseline_score", "candidate_score",
                                     "baseline_receipt_sha256", "candidate_receipt_sha256"})
        self.assertTrue(finish.call_args.kwargs["evaluating"])

    def test_control_read_absent_migration_is_fail_closed(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertIsNone(NumericExecutions.read(self.cursor, self.scope, uuid4()))
        self.assertEqual(self.cursor.execute.call_count, 1)
