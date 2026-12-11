"""The evaluator can consume an exact persisted approval without a client-owned grant."""

import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.development.reviewed_python_binding import evaluator_binding_loader
from research.evaluation.python_contract_proposal import PythonEvaluationProposal
from research.experiments.research_environment import MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget
from research.kernel import Scope, fingerprint
from research.persistence.object_result_transport import ObjectResultTransport


class ReviewedPythonBindingTest(TestCase):
    def pack(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        w, p = self.scope.workspace_id, self.scope.project_id
        dataset = ObjectDatasetHandle(w, p, uuid4(), uuid4(), "a"*64, "b"*64, 5000,
                                      "application/json", "development_features")
        budget = ResearchResourceBudget(1, 256*MIB, 128*MIB, 35, 8, 4, 128*MIB, 64, 32, MIB, MIB,
                                        128*1024, 0, 0, 0, 4096, 250, 1400, MIB)
        self.env = ResearchEnvironment(w, p, "docker.io/library/python@sha256:" + "1"*64, budget, datasets=(dataset,))
        proposal = PythonEvaluationProposal(dataset="fixtures", reference_baseline="reference",
                                            resource_profile="small-cpu", metric="mae", k=None,
                                            minimum_improvement=0.25, workload="Fixed test cohort")
        require = proposal.model_dump(mode="json")
        self.plan = uuid4()
        return {
            "comparison": str(uuid4()), "proposal": require,
            "review": dict(workspace_id=str(w), project_id=str(p), plan_id=str(self.plan),
                plan_sha256="f"*64, proposal_sha256=fingerprint(require), dataset="fixtures",
                reference_baseline="reference", resource_profile="small-cpu", metric="mae", k=None,
                minimum_improvement=0.25, split="development", dataset_id=str(dataset.dataset_id),
                dataset_version_id=str(dataset.version_id), development_split_id=str(uuid4()),
                environment_sha256=self.env.environment_sha256, baseline_version_sha256="c"*64,
                output_schema_sha256="d"*64),
            "baseline_profile": ["reference", 1, "3"*64], "candidate_profile": ["candidate", 1, "4"*64],
            "baseline": {"version_sha256":"c"*64}, "candidate": {"version_sha256":"e"*64},
            "environment": self.env.provenance(), "cohort_sha256":"5"*64,
            "feature": {"bucket":"ar-sources", "key":"fixture", "version_id":"pinned",
                        "sha256":"b"*64, "size_bytes":5000},
        }

    def test_retry_unbound_then_skip_after_durable_acceptance(self):
        binding = evaluator_binding_loader(json.dumps([self.pack()]))
        worker = ObjectResultTransport(None, self.scope, expected_image_ref=self.env.image_ref,
                                       approved_environment=Mock(return_value=True))
        with patch.object(worker, "bind_reviewed_comparison", side_effect=[False, True]) as bind:
            binding(worker, self.scope)
            binding(worker, self.scope)
            binding(worker, self.scope)
        self.assertEqual(bind.call_count, 2)
        self.assertEqual(bind.call_args.args[0], self.plan)
        self.assertEqual(bind.call_args.kwargs["plan_sha256"], "f"*64)

    def test_no_cross_project_unpinned_runtime_or_duplicate_approval(self):
        entry = self.pack()
        binding = evaluator_binding_loader(json.dumps([entry]))
        worker = ObjectResultTransport(None, self.scope)
        with self.assertRaises(PermissionError):
            binding(worker, self.scope)
        with self.assertRaises(PermissionError):
            binding(worker, Scope.parse(uuid4(), uuid4()))
        with self.assertRaises(ValueError):
            evaluator_binding_loader(json.dumps([entry, entry]))
        entry["proposal"]["dataset"] = "drifted"
        with self.assertRaises(PermissionError):
            evaluator_binding_loader(json.dumps([entry]))

    def test_successor_binding_reuses_a_separately_pinned_profile_not_the_parent(self):
        entry = self.pack()
        entry["successor_profile"] = ["revised", 3, "6"*64]
        bind = evaluator_binding_loader(json.dumps([entry]))
        worker = ObjectResultTransport(None, self.scope, expected_image_ref=self.env.image_ref,
                                       approved_environment=Mock(return_value=True))
        with (patch.object(worker, "bind_reviewed_comparison", return_value=True),
              patch("research.persistence.object_model_feedback.bind_reviewed_successor", side_effect=[False, True]) as next_review):
            bind(worker, self.scope)
            bind(worker, self.scope)
            bind(worker, self.scope)
        self.assertEqual(next_review.call_count, 2)
        next_review.assert_called_with(worker, self.plan, profile_slug="revised", revision=3, contract_sha256="6"*64)
