"""Offline object-scorer -> revision worker -> object-scorer boundary.

SQL claims/ledger, provider transport, native guest execution and immutable
object storage are fixtures; production claims, scores and receipts are not created.
"""
from contextlib import nullcontext
from dataclasses import asdict, replace
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.evaluation.object_research_worker import work_object_evaluation
from research.evaluation.research_metrics import ResearchMetricSpec
from research.experiments.workspace import ExperimentalWorkspace
from research.intelligence.model_runtime import build_local_objective_runtime
from research.kernel import fingerprint
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.object_research_revision import OBJECT_REVISION_JOB_TYPE
from research.persistence import object_model_feedback as feedback
from . import test_object_research_metrics as fixtures


class ObjectTwoRoundBoundaryTest(TestCase):
    def test_first_aggregate_reaches_worker_and_second_scorer_uses_exact_child(self):
        f = fixtures.ObjectMetricsTests()
        f.setUp()
        original = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py",
            "files": [{"path": "main.py", "kind": "source", "content": "print(0)"}],
            "metric": "MAE", "baseline": "fixed", "acceptance_criterion": "reduce error",
            "representative_inputs": "synthetic scalar inputs",
        }).manifest()
        # Deterministic output fixture; the real independent worker derives
        # both scores from these predictions, never from a preloaded score.
        cases = [{"sample_id": "case-a", "target": 2}, {"sample_id": "case-b", "target": 3}]
        raw_cases = json.dumps(cases, separators=(",", ":")).encode()
        case_ref = ObjectRef("ar-benchmarks", "private/versioned/cases", str(uuid4()),
                             sha256(raw_cases).hexdigest(), len(raw_cases))
        case_store = fixtures.FakeVersionedStore()
        case_store.versions[case_ref] = (raw_cases,)
        baseline = f.lane("a", [1, 2])
        first = replace(f.lane("b", [0, 0]), workspace_version_sha256=original["version_sha256"])
        metric = ResearchMetricSpec("mae")
        evaluation = uuid4()

        def score(candidate, job):
            authority = f.approve(metric, cases, baseline, candidate)
            claim = {
                "id": str(job), "fence": 4, "execution_profile": "research-python-v2",
                "environment": f.env.provenance(), "environment_sha256": f.env.environment_sha256,
                "image_digest": f.env.image_digest, "metric": metric.metric, "k": metric.k,
                "development_split_id": str(f.split), "input_sha256": authority.input_sha256,
                "protected_cohort_sha256": authority.protected_cohort_sha256,
                "runtime_version": authority.runtime_version, "baseline_version": baseline.workspace_version_sha256,
                "candidate_version": candidate.workspace_version_sha256,
                "baseline_receipt_sha256": baseline.receipt_sha256, "candidate_receipt_sha256": candidate.receipt_sha256,
                "case_object": asdict(case_ref), "case_count": len(cases),
                "pair": {key: asdict(lane) | {"attempt_id": str(lane.attempt_id)}
                         for key, lane in (("baseline", baseline), ("candidate", candidate))},
            }
            queue = Mock()
            queue.claim_evaluation.return_value = claim
            queue.evaluation_active.return_value = True
            self.assertTrue(work_object_evaluation(queue, scope=f.scope, worker_id="scorer",
                            prediction_store=f.store, case_store=case_store, python_image_digest=f.env.image_digest))
            self.assertEqual(queue.finish_evaluation.call_args.args, (job, "scorer", 4))
            return queue.finish_evaluation.call_args.kwargs["scores"], authority

        initial, original_authority = score(first, evaluation)
        self.assertEqual((initial.baseline_score, initial.candidate_score, initial.improvement), (1, 2.5, -1.5))
        response = {"action": "revise", "edits": [{"path": "main.py",
                    "parent_file_sha256": original["files"][0]["sha256"], "content": "print(2)"}]}
        provider = Mock(return_value={"model": "exact-model", "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                                     "choices": [{"message": {"content": json.dumps(response)}}]})
        runtime = build_local_objective_runtime({"OPENAI_API_KEY": "synthetic-key", **{
            f"RECURSION_{role}_MODEL": "openai/exact-model" for role in ("PLANNER", "RESEARCH", "REASONING")
        }}, completion_fn=provider)
        plan = uuid4()
        context = {
            "plan_id": str(plan), "comparison_id": str(uuid4()), "evaluation_job_id": str(evaluation),
            "parent": original, "prior_version": first.workspace_version_sha256, "editable_paths": ["main.py"],
            "minimum_improvement": .1, "result": asdict(initial),
            "baseline_version": baseline.workspace_version_sha256, "environment_sha256": f.env.environment_sha256,
            "approval_sha256": fingerprint(asdict(initial)), "baseline_workspace_sha256": "a" * 64,
            "baseline_receipt_sha256": initial.baseline_receipt_sha256,
            "candidate_receipt_sha256": initial.candidate_receipt_sha256,
        }
        _, comparison, _, operation, digest, _ = feedback._prepare(f.scope, context, runtime)
        binding = {"request_sha256": digest, "comparison_id": str(comparison), "evaluation_job_id": str(evaluation),
                   "iteration": 1, "investigation_payload": {
                       "model_execution": "local_development", "automatic_restricted_execution": True,
                       "python_evaluation_draft": True,
                       "model_budget": {"max_calls": 6, "max_tokens": 24000, "max_iterations": 1},
                       "model_runtime_sha256": fingerprint(runtime.config.model_dump(mode="json")),
                   }}
        job = Mock(id=uuid4(), fencing_token=7, payload={"plan_id": str(plan)}, operation_key=operation,
                   job_type=OBJECT_REVISION_JOB_TYPE, attempt_count=1, max_attempts=3)
        cursor, queue = Mock(rowcount=1), Mock()
        queue._transaction.side_effect = lambda: nullcontext(cursor)
        queue._claim.return_value = job
        queue.maintain_lease.return_value = nullcontext(lambda: True)

        def execute(sql, params=None):
            if sql.startswith("SELECT ar.lock_object_model_revision"):
                cursor.fetchone.return_value = (binding,)
            elif "SELECT request_sha256, result" in sql:
                cursor.fetchone.return_value = None
            elif "SELECT count(*), coalesce(sum" in sql:
                cursor.fetchone.return_value = (2, 1000, 0)
            else:
                cursor.fetchone.return_value = (True,)

        cursor.execute.side_effect = execute
        with (patch.object(feedback, "PostgresJobs", return_value=queue),
              patch.object(feedback, "_context", return_value=context)):
            self.assertTrue(feedback.work_object_model_feedback(
                Mock(), f.scope, "revision-worker", lambda: nullcontext(new_checkpointer()),
                objective_runtime=runtime, metered_enabled=False,
            ))
        provider.assert_called_once()
        request = str(provider.call_args)
        self.assertIn("-1.5", request)
        self.assertNotIn("case-a", request)
        self.assertNotIn(initial.candidate_receipt_sha256, request)
        sql, args = cursor.execute.call_args.args
        self.assertIn("finish_object_model_revision", sql)
        child = args[-3].obj
        self.assertEqual(child["parent_sha256"], original["version_sha256"])
        self.assertNotEqual(child["version_sha256"], original["version_sha256"])
        revised = replace(f.lane("b", [2, 3]), workspace_version_sha256=child["version_sha256"])
        later, later_authority = score(revised, uuid4())
        self.assertEqual((later.baseline_score, later.candidate_score, later.improvement), (1, 0, 1))
        self.assertEqual(later_authority.protected_cohort_sha256, original_authority.protected_cohort_sha256)
        self.assertEqual(later_authority.environment_sha256, original_authority.environment_sha256)
        self.assertEqual(later_authority.baseline_receipt_sha256, original_authority.baseline_receipt_sha256)
        self.assertNotEqual(later.candidate_receipt_sha256, initial.candidate_receipt_sha256)