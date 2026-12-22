"""Fence and authorize object-v2 provider operations before dispatch or receipt replay."""
from contextlib import nullcontext
from dataclasses import replace
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.evaluation.research_metrics import ResearchMetricResult
from research.experiments.workspace import ExperimentalWorkspace
from research.intelligence.gateway import GatewayRequest
from research.intelligence.gateway_errors import OperationMismatchError, PolicyDeniedError, RouteIneligibleError
from research.kernel import Scope, fingerprint
from research.orchestration.object_research_revision import (
    OBJECT_REVISION_JOB_TYPE, OBJECT_REVISION_OUTPUT_TOKENS, ObjectRevisionResponse,
    build_object_revision_request, object_revision_operation,
)
from research.persistence.objective_model_calls import ObjectiveModelCalls


class ObjectModelLedgerGuardTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.comparison, self.evaluation = uuid4(), uuid4(), uuid4()
        self.operation = object_revision_operation(self.scope, self.plan, self.comparison, self.evaluation, 1)
        self.job = SimpleNamespace(id=uuid4(), fencing_token=7, operation_key=self.operation,
                                   job_type=OBJECT_REVISION_JOB_TYPE, payload={})
        self.runtime = SimpleNamespace(plan_route_id="approved", config=Mock(), gateway=Mock())
        self.runtime.config.model_dump.return_value = {"route": "existing"}
        self.runtime.gateway.operation_digest.return_value = "a" * 64
        self.cursor = Mock()
        self.jobs = Mock()
        self.jobs._transaction.side_effect = lambda: nullcontext(self.cursor)
        self.approval = {"model_runtime_sha256": fingerprint({"route": "existing"}), "model_execution": "approved_budget"}
        self.authorization = dict(
            investigation_payload=self.approval, comparison_id=str(self.comparison), evaluation_job_id=str(self.evaluation),
            iteration=1, request_sha256="a" * 64,
        )
        parent = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": "print(1)"}],
            "metric": "MAE", "baseline": "fixed", "acceptance_criterion": "smaller",
            "representative_inputs": "numeric events",
        }).manifest()
        self.request = build_object_revision_request(
            result=ResearchMetricResult("mae", None, "minimize", 12, 1., 2., 1., -1., "a" * 64, "b" * 64),
            prior_manifest=parent, prior_version=parent["version_sha256"], editable_paths=("main.py",),
            minimum_improvement=0.1,
        )

    def ledger(self, **options):
        return ObjectiveModelCalls(self.jobs, self.scope, self.plan, self.job, "scoped-owner", self.runtime, **options)

    def test_missing_authorization_fails_closed_before_saved_receipt_or_provider(self):
        self.cursor.fetchone.return_value = (False,)
        with self.assertRaisesRegex(RouteIneligibleError, "not installed"):
            self.ledger(object_revision=True).invoke("approved", self.operation, self.request)
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.runtime.gateway.invoke.assert_not_called()

    def test_replay_reauthorizes_exact_lease_and_scope_before_reading_saved_result(self):
        self.cursor.fetchone.side_effect = [(True,), (self.authorization,), ("a" * 64, {"action": "stop", "edits": []})]
        replay = self.ledger(object_revision=True).invoke("approved", self.operation, self.request)
        self.assertEqual(replay.action, "stop")
        calls = self.cursor.execute.call_args_list
        self.assertIn("ar.lock_object_model_revision", calls[1].args[0])
        self.assertEqual(calls[1].args[1], (self.scope.workspace_id, self.scope.project_id, self.plan,
                                           self.job.id, "scoped-owner", self.job.fencing_token))
        self.assertIn("ar.objective_model_calls", calls[2].args[0])
        self.runtime.gateway.invoke.assert_not_called()

    def test_revoked_or_mismatched_definer_pins_do_not_release_saved_output(self):
        for value, expected_error in (
            (None, RouteIneligibleError),
            (self.authorization | {"request_sha256": "b" * 64}, OperationMismatchError),
            (self.authorization | {"evaluation_job_id": str(uuid4())}, OperationMismatchError),
            (self.authorization | {"iteration": 2}, OperationMismatchError),
            (self.authorization | {"investigation_payload": {}}, RouteIneligibleError),
        ):
            with self.subTest(value=value):
                self.cursor.reset_mock()
                self.cursor.fetchone.side_effect = [(True,), (value,)]
                with self.assertRaises(expected_error):
                    self.ledger(object_revision=True).invoke("approved", self.operation, self.request)
                self.assertEqual(self.cursor.execute.call_count, 2)
        self.runtime.gateway.invoke.assert_not_called()

    def test_modes_cannot_cross_to_normal_or_unbounded_requests(self):
        wrong_cap = GatewayRequest(kind="plan", structured_input="{}", structured_contract=ObjectRevisionResponse,
                                   max_output_tokens=1)
        for mode, route, operation, request in (
            (False, "approved", self.operation, self.request),
            (False, "approved", "ordinary", self.request),
            (True, "approved", "ordinary", self.request),
            (True, "other-route", self.operation, self.request),
            (True, "approved", self.operation, wrong_cap),
        ):
            with self.subTest(mode=mode, route=route, operation=operation):
                with self.assertRaises(PolicyDeniedError):
                    self.ledger(object_revision=mode).invoke(route, operation, request)
        self.job.job_type = "repository_fixture_investigation"
        with self.assertRaises(PolicyDeniedError):
            self.ledger().invoke("approved", self.operation, self.request)
        self.runtime.gateway.operation_digest.assert_not_called()


    def test_new_dispatch_uses_same_campaign_call_cap_as_initial_investigation(self):
        from research.intelligence.gateway_errors import ObjectiveModelBudgetExceeded

        local = self.authorization | {"investigation_payload": self.approval | {
            "model_execution": "local_development", "model_budget": {"max_calls": 2, "max_tokens": 24000},
        }}
        self.runtime.local_development = True
        self.runtime.ledger = SimpleNamespace(capture=lambda: nullcontext([]))
        # No saved receipt; the protected admission must re-check the same lease, then count
        # the original plan's two previous calls before any provider transport can start.
        self.cursor.fetchone.side_effect = [(True,), (local,), None, (True,), (local,), (2, 6000, 0)]
        started = Mock()

        def invoke_inside_guard(route, request, *, scope, operation_key, admit_operation):
            admit_operation(SimpleNamespace(charge_class="metered"), None, None, 2200, 0)
            started()

        self.runtime.gateway.invoke.side_effect = invoke_inside_guard
        with self.assertRaises(ObjectiveModelBudgetExceeded):
            self.ledger(object_revision=True).invoke("approved", self.operation, self.request)
        started.assert_not_called()
        self.assertEqual(sum("SELECT ar.lock_object_model_revision(" in call.args[0]
                             for call in self.cursor.execute.call_args_list), 2)
        self.assertEqual(self.cursor.execute.call_args.args[1], (self.scope.workspace_id, self.scope.project_id, self.plan))


    def test_envelope_rejects_private_records_and_unpinned_parent_source(self):
        for unsupported in ("private_records", "source edit"):
            payload = json.loads(self.request.structured_input)
            if unsupported == "private_records":
                payload["aggregate"]["labels"] = [True]
            else:
                payload["editable_source"][0]["content"] += " # unpinned"
            request = replace(self.request, structured_input=json.dumps(payload, separators=(",", ":")))
            with self.assertRaisesRegex(PolicyDeniedError, "approved data envelope"):
                self.ledger(object_revision=True).invoke("approved", self.operation, request)
        self.runtime.gateway.operation_digest.assert_not_called()



class BuilderJsonDiagnosticTests(TestCase):
    def test_receipt_metadata_is_bounded_and_does_not_keep_provider_bytes(self):
        from research.intelligence.litellm_adapter import LiteLLMRequestError
        from research.persistence.objective_model_calls import _builder_json_diagnostic

        error = LiteLLMRequestError("fixed rejection", reason="invalid_json")
        raw = {"category": "json_syntax", "position": 42, "line": 2, "column": 6,
               "structured_output": "schema", "finish_reason": "stop", "provider_body": "private"}
        error.json_diagnostic = raw
        expected = {k: v for k, v in raw.items() if k != "provider_body"}
        self.assertEqual(_builder_json_diagnostic(error), expected)
        for position in (-1, True, 1_048_577, "private"):
            error.json_diagnostic = raw | {"position": position}
            self.assertIsNone(_builder_json_diagnostic(error))
        error.json_diagnostic = raw | {"finish_reason": "private", "structured_output": "private"}
        self.assertEqual(set(_builder_json_diagnostic(error)), {"category", "position", "line", "column"})
        error.reason = "invalid_structure"
        self.assertIsNone(_builder_json_diagnostic(error))
