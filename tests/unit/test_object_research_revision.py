"""Object-workspace revisions are unmeasured, scoped and restart-idempotent."""

from dataclasses import asdict, replace
import json
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.evaluation.research_metrics import ResearchMetricResult
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.object_research_revision import (
    checkpointed_object_research_revision, revision_aggregate_from_object_result,
)


class ObjectResearchRevisionTests(TestCase):
    def setUp(self):
        self.store = new_checkpointer()
        self.parent = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py", "files": [
                {"path": "main.py", "kind": "source", "content": "print(1)"},
                {"path": "fixed.py", "kind": "source", "content": "print('fixed')"},
                {"path": "extra.csv", "kind": "development_data", "content": "mock-not-for-model"},
            ],
            "metric": "MAE", "baseline": "fixed benchmark",
            "acceptance_criterion": "smaller", "representative_inputs": "numeric events",
        }).manifest()
        self.file_sha = next(item["sha256"] for item in self.parent["files"] if item["path"] == "main.py")
        self.response = {"action": "revise", "edits": [
            {"path": "main.py", "parent_file_sha256": self.file_sha, "content": "print(2)"},
        ]}
        self.call = Mock(return_value=self.response)
        self.validate = Mock(return_value=True)
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.comparison, self.evaluation = uuid4(), uuid4(), uuid4()
        self.result = ResearchMetricResult("mae", None, "minimize", 12, 1., 2., 1., -1., "a" * 64, "b" * 64)

    def propose(self, **changes):
        return checkpointed_object_research_revision(self.store, **({
            "scope": self.scope, "plan_id": self.plan, "comparison_id": self.comparison,
            "evaluation_job_id": self.evaluation, "result": self.result,
            "prior_manifest": self.parent, "prior_version": self.parent["version_sha256"],
            "baseline_version": "c" * 64, "environment_sha256": "d" * 64,
            "evaluation_contract_sha256": "e" * 64, "editable_paths": ("main.py",),
            "iteration": 1, "iteration_limit": 3, "minimum_improvement": .1, "remaining_model_calls": 2,
            "route": "approved-route", "call": self.call, "alive": lambda: True, "validate_child": self.validate,
        } | changes))

    def test_cosmetic_revision_does_not_spend_an_evaluation(self):
        self.response["edits"][0]["content"] = "# Changed\nprint( 1 )"
        self.assertIsNone(self.propose())
        self.validate.assert_not_called()

    def test_documentation_and_standalone_literals_do_not_count_as_algorithm_changes(self):
        self.response["edits"][0]["content"] = '"New method"\nprint(1)\n42'
        self.assertIsNone(self.propose())
        self.validate.assert_not_called()

    def test_revision_allowance_matches_edit_size_and_is_checked(self):
        from research.orchestration.object_research_revision import _revision_allowance, verify_object_revision_request
        self.propose()
        request = self.call.call_args.args[-1]
        verify_object_revision_request(request)
        self.assertGreater(_revision_allowance([{"content": "x" * 6000}]), request.output_allowance)
        with self.assertRaises(ValueError):
            verify_object_revision_request(replace(request, max_output_tokens=request.output_allowance + 1))

    def test_model_gets_exact_eligible_parent_and_aggregate_only_and_output_is_unmeasured(self):
        proposal = self.propose()
        self.assertEqual(proposal, self.propose())
        self.call.assert_called_once()
        self.assertEqual(self.validate.call_count, 2)  # initial and replay authorization
        route, operation, request = self.call.call_args.args
        self.assertEqual(route, "approved-route")
        self.assertTrue(operation.startswith("object-research-v2-revision:"))
        payload = json.loads(request.structured_input)
        self.assertEqual(payload["aggregate"]["improvement"], -1.0)
        self.assertAlmostEqual(payload["execution_contract"]["additional_gain_needed"], 1.1)
        self.assertEqual(payload["editable_source"], [
            {"path": "main.py", "parent_file_sha256": self.file_sha, "content": "print(1)"}])
        self.assertNotIn("mock-not-for-model", request.structured_input)
        self.assertNotIn(self.result.baseline_receipt_sha256, request.structured_input)
        self.assertEqual(proposal.manifest["parent_sha256"], self.parent["version_sha256"])
        self.assertEqual(proposal.next_iteration, 2)
        self.assertEqual(proposal.manifest["execution_status"], "awaiting_isolated_runner")
        self.assertEqual(proposal.manifest["design"], self.parent["design"])
        self.assertEqual(proposal.manifest["files"][:-1], self.parent["files"][:-1])
        with self.assertRaisesRegex(ValueError, "checkpoint inputs changed"):
            self.propose(environment_sha256="f" * 64)

    def test_exhausted_qualified_or_stale_never_call_model(self):
        self.assertIsNone(self.propose(remaining_model_calls=0))
        self.assertIsNone(self.propose(iteration=3))
        self.assertIsNone(self.propose(result=replace(self.result, candidate_score=.5,
                                                      candidate_minus_baseline=-.5, improvement=.5)))
        with self.assertRaisesRegex(RuntimeError, "lease"):
            self.propose(alive=lambda: False)
        with self.assertRaisesRegex(ValueError, "arithmetic"):
            self.propose(result=replace(self.result, improvement=69.0))
        self.call.assert_not_called()

    def test_tiny_claimed_gain_cannot_turn_a_tie_into_success(self):
        with self.assertRaisesRegex(ValueError, "arithmetic"):
            self.propose(result=replace(self.result, candidate_score=1., candidate_minus_baseline=0.,
                                        improvement=1e-14), minimum_improvement=0.)
        self.call.assert_not_called()

    def test_wrong_path_digest_syntax_or_repeated_child_never_published(self):
        for edit in ({"path": "fixed.py"}, {"parent_file_sha256": "f" * 64}, {"content": "def incomplete("}):
            with self.subTest(edit=edit):
                self.store = new_checkpointer()
                self.call.return_value = {"action": "revise", "edits": [self.response["edits"][0] | edit]}
                self.assertIsNone(self.propose())
        self.validate.assert_not_called()
        self.store = new_checkpointer()
        self.call.return_value = self.response
        proposal = self.propose()
        self.store = new_checkpointer()
        self.assertIsNone(self.propose(tried_workspace_sha256=(proposal.manifest["workspace_sha256"],)))

    def test_failed_profile_gate_and_explicit_model_stop_are_checkpointed(self):
        self.validate.return_value = False
        self.assertIsNone(self.propose())
        self.assertIsNone(self.propose())
        self.call.assert_called_once()
        self.store = new_checkpointer()
        self.call.return_value = {"action": "stop", "edits": []}
        self.assertIsNone(self.propose())


    def test_revoked_profile_blocks_checkpoint_replay_without_reasking_gateway(self):
        self.assertIsNotNone(self.propose())
        self.validate.return_value = False
        self.assertIsNone(self.propose())
        self.call.assert_called_once()

    def test_checkpoint_refuses_changed_frozen_pins_before_gateway_or_child_validation(self):
        self.assertIsNotNone(self.propose())
        self.validate.reset_mock()
        changes = (
            {"baseline_version": "f" * 64},
            {"environment_sha256": "f" * 64},
            {"evaluation_contract_sha256": "f" * 64},
            {"result": replace(self.result, baseline_receipt_sha256="f" * 64)},
            {"result": replace(self.result, candidate_receipt_sha256="f" * 64)},
        )
        for changed_pin in changes:
            with self.subTest(pin=next(iter(changed_pin))):
                with self.assertRaisesRegex(ValueError, "checkpoint inputs changed"):
                    self.propose(**changed_pin)
        self.call.assert_called_once()
        self.validate.assert_not_called()

    def test_resume_before_start_merge_requires_the_exact_persisted_input_pin(self):
        from langgraph.checkpoint.memory import InMemorySaver

        class CrashAfterInputCheckpoint(InMemorySaver):
            crash = True

            def put(self, config, checkpoint, metadata, new_versions):
                saved = super().put(config, checkpoint, metadata, new_versions)
                if self.crash and metadata.get("source") == "input":
                    self.crash = False
                    raise RuntimeError("synthetic worker loss after synced input checkpoint")
                return saved

        self.store = CrashAfterInputCheckpoint()
        with self.assertRaisesRegex(RuntimeError, "after synced input checkpoint"):
            self.propose()
        self.call.assert_not_called()
        with self.assertRaisesRegex(ValueError, "checkpoint inputs changed"):
            self.propose(environment_sha256="f" * 64)
        self.call.assert_not_called()
        recovered = self.propose()
        self.assertIsNotNone(recovered)
        self.assertEqual(self.propose(), recovered)
        self.call.assert_called_once()

    def test_revision_accepts_the_full_independently_scored_regression_range(self):
        from research.orchestration.object_research_revision import verify_object_revision_request

        for metric in ("mae", "rmse"):
            with self.subTest(metric=metric):
                self.store = new_checkpointer()
                self.call.reset_mock()
                losses = replace(self.result, metric=metric, baseline_score=1e12, candidate_score=2e12,
                                 candidate_minus_baseline=1e12, improvement=-1e12)
                self.assertIsNotNone(self.propose(result=losses))
                self.call.assert_called_once()
                request = self.call.call_args.args[-1]
                verify_object_revision_request(request)
                self.assertEqual(json.loads(request.structured_input)["aggregate"]["candidate_score"], 2e12)

    def test_two_checkpoint_recovery_with_empty_error_and_completed_pending_writes(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from psycopg.errors import QueryCanceled

        class InterruptedSaver(InMemorySaver):
            def __init__(self, boundary):
                super().__init__()
                self.boundary = boundary

            def put(self, config, checkpoint, metadata, new_versions):
                step = metadata.get("step")
                if step == 1 and self.boundary == "pending_output":
                    self.boundary = None
                    raise RuntimeError("synthetic loss before completed snapshot")
                saved = super().put(config, checkpoint, metadata, new_versions)
                if step == 0 and self.boundary == "no_writes":
                    self.boundary = None
                    raise RuntimeError("synthetic loss after proposal checkpoint")
                return saved

        for boundary, pending in (("no_writes", ()), ("node_error", ("__error__",)),
                                  ("pending_output", ("proposal",))):
            with self.subTest(boundary=boundary):
                self.store = InterruptedSaver(boundary)
                self.call.reset_mock()
                liveness_checks = 0

                def alive():
                    nonlocal liveness_checks
                    liveness_checks += 1
                    if boundary == "node_error" and liveness_checks == 2:
                        raise QueryCanceled("synthetic local query cancellation before dispatch")
                    return True

                with self.assertRaises(QueryCanceled if boundary == "node_error" else RuntimeError):
                    self.propose(alive=alive)
                history = tuple(self.store.list(None))
                self.assertEqual([(row.metadata["source"], row.metadata["step"]) for row in history],
                                 [("loop", 0), ("input", -1)])
                self.assertEqual(tuple(write[1] for write in history[0].pending_writes), pending)
                prior_calls = int(boundary == "pending_output")
                self.assertEqual(self.call.call_count, prior_calls)
                with self.assertRaisesRegex(ValueError, "checkpoint inputs changed"):
                    self.propose(environment_sha256="f" * 64)
                self.assertEqual(self.call.call_count, prior_calls)
                recovered = self.propose()
                self.assertIsNotNone(recovered)
                self.assertEqual(self.propose(), recovered)
                self.call.assert_called_once()

    def test_lease_loss_after_gateway_reuses_same_operation_on_resume(self):
        active = [True]
        saved_responses = {}
        seen = []

        def idempotent_gateway(route, key, request):
            seen.append((route, key, request.structured_input))
            if key not in saved_responses:
                saved_responses[key] = self.response
                active[0] = False
            return saved_responses[key]

        with self.assertRaisesRegex(RuntimeError, "lease"):
            self.propose(call=idempotent_gateway, alive=lambda: active[0])
        active[0] = True
        self.assertIsNotNone(self.propose(call=idempotent_gateway, alive=lambda: active[0]))
        self.assertEqual(len(saved_responses), 1)  # Mock operation ledger; not a live call.
        self.assertEqual(seen[0], seen[1])

    def test_scope_join_must_supply_exact_published_service_result(self):
        pins = {"comparison_id": self.comparison, "prior_version": self.parent["version_sha256"],
                "baseline_receipt_sha256": self.result.baseline_receipt_sha256,
                "candidate_receipt_sha256": self.result.candidate_receipt_sha256}
        row = {"comparison_id": str(self.comparison), "workspace_version_sha256": pins["prior_version"],
               "status": "succeeded", "result": asdict(self.result)}
        self.assertEqual(revision_aggregate_from_object_result(row, **pins), self.result)
        self.assertIsNone(revision_aggregate_from_object_result(row | {"status": "scoring", "result": None}, **pins))
        with self.assertRaisesRegex(ValueError, "cannot precede"):
            revision_aggregate_from_object_result(row | {"status": "scoring"}, **pins)
        with self.assertRaisesRegex(ValueError, "revision parent"):
            revision_aggregate_from_object_result(row | {"comparison_id": str(uuid4())}, **pins)
        with self.assertRaisesRegex(ValueError, "receipt pair"):
            revision_aggregate_from_object_result(row, **(pins | {"candidate_receipt_sha256": "d" * 64}))
        with self.assertRaisesRegex(ValueError, "exact published aggregate"):
            revision_aggregate_from_object_result(row | {"result": row["result"] | {"labels": ["never"]}}, **pins)
