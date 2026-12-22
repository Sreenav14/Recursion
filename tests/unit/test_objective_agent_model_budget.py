"""Offline admission tests for the opt-in objective specialist policy."""

from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4, uuid5

from pydantic import ValidationError

from research.intelligence.gateway_errors import (
    ObjectiveModelBudgetExceeded, OperationMismatchError, PolicyDeniedError, RouteIneligibleError,
)
from research.intelligence.usage import UsageLedger
from research.kernel import Scope, fingerprint
from research.kernel.research_contracts import ObjectiveModelBudget
from research.persistence.objective_model_calls import ObjectiveModelCalls


class SpecialistModelBudgetTests(TestCase):
    def setUp(self):
        self.cursor = Mock(rowcount=1)
        self.gateway = Mock()
        self.gateway.operation_digest.return_value = "a" * 64
        self.gateway.operation_context_bytes.return_value = 512
        self.transport = Mock()
        self.result = Mock()
        self.result.model_dump.return_value = {"summary": "candidate"}
        self.runtime = SimpleNamespace(gateway=self.gateway, ledger=UsageLedger(), local_development=False)
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.plan = uuid4()
        self.id = str(uuid5(self.plan, "objective-specialist:0"))
        self.policy = {"max_calls": 2, "max_tokens": 1500, "max_context_bytes": 1024, "max_active": 1}
        self.payload = {"model_execution": "approved_budget", "model_budget": {
            "max_spend_micros": 1000, "max_tokens": 9000, "max_calls": 6,
            "specialist_budget": self.policy,
        }}
        self.job = SimpleNamespace(id=uuid4(), fencing_token=12, payload=self.payload)
        self.request = SimpleNamespace(kind="specialist", research_assignment={
            "id": self.id, "role": "Methods", "question": "What is testable?", "profile": "research",
            "parent_id": None, "iteration": 0, "creation_reason": "Approved plan assigns one question.",
        }, structured_input="{}", output_allowance=200, structured_contract=Mock())
        self.card = Mock(version="card-v1")
        self.route = SimpleNamespace(charge_class="metered", provider="paid", route_id="route")

        @contextmanager
        def transaction():
            yield self.cursor

        def invoke(route_id, request, *, scope, operation_key, admit_operation):
            admit_operation(self.route, self.card, None, 150, 50)
            self.transport()
            self.runtime.ledger.record("specialist", "model", 126, 20, "provider", provider_charge_micros=35)
            return SimpleNamespace(result=self.result)

        self.gateway.invoke.side_effect = invoke
        self.calls = ObjectiveModelCalls(SimpleNamespace(_transaction=transaction), self.scope, self.plan,
                                         self.job, "worker", self.runtime, metered_enabled=True)

    def returned_rows(self, *specialist, payload=None, saved=None):
        self.cursor.fetchone.side_effect = [saved, (payload or self.payload, "running"), (1, 150, 0), *specialist]

    def run_metered(self, operation):
        with (
            patch("research.persistence.objective_model_calls.require_metered_objective_rate",
                  return_value=(uuid4(), 600)),
            patch("research.persistence.objective_model_calls.price_quote", return_value=80),
            patch("research.persistence.objective_model_calls.lock_request_token_windows", return_value=()),
        ):
            return self.calls.invoke("route", operation, self.request)

    def test_legacy_payload_and_serialization_are_unchanged(self):
        old = {"max_spend_micros": 0, "max_tokens": 24000, "max_calls": 6, "max_iterations": 1}
        self.assertEqual(ObjectiveModelBudget.from_job({}).model_dump(), old)
        with self.assertRaises(ValidationError):
            ObjectiveModelBudget.model_validate({"max_tokens": 512, "specialist_budget": self.policy})
        with self.assertRaises(ValidationError):
            ObjectiveModelBudget.model_validate({"specialist_budget": self.policy | {"max_active": 4}})

    def test_concise_retry_reserves_again_for_the_same_specialist(self):
        self.returned_rows((1, 500))
        self.assertIs(self.run_metered(self.id + ":concise"), self.result)
        queries = self.cursor.execute.call_args_list
        hard_cap_query = next(q.args for q in queries if "result->'assignment'->>'id'" in q.args[0])
        self.assertEqual(hard_cap_query[1], (self.scope.workspace_id, self.scope.project_id, self.plan, self.id))
        insert = next(q.args[1] for q in queries if "INSERT INTO ar.objective_model_calls" in q.args[0])
        self.assertEqual(insert[7], 800)
        result = json.loads(insert[-1])
        self.assertEqual(result["assignment"], self.request.research_assignment)
        self.assertEqual(result["specialist_budget_sha256"], fingerprint(self.policy))
        self.transport.assert_called_once()

    def test_cap_denials_happen_before_provider_dispatch(self):
        for row, gate in (((2, 100), "specialist_calls"), ((1, 701), "specialist_tokens")):
            with self.subTest(row=row):
                self.returned_rows(row)
                with self.assertRaisesRegex(ObjectiveModelBudgetExceeded, "specialist call or token") as caught:
                    self.run_metered(self.id + ":concise")
                self.assertEqual(caught.exception.gate.value, gate)
        self.transport.assert_not_called()
        self.assertFalse(any("INSERT INTO ar.objective_model_calls" in q.args[0]
                             for q in self.cursor.execute.call_args_list))

    def test_malformed_response_settles_safe_metadata_and_exact_replay_does_not_dispatch(self):
        from research.intelligence.gateway_errors import RejectedModelResponse
        from research.intelligence.litellm_adapter import LiteLLMResearchModels, LiteLLMRequestError
        from research.orchestration.objective_research import WorkspaceSpecialistResult

        initial_invoke = self.gateway.invoke.side_effect

        def rejected(*args, **kwargs):
            initial_invoke(*args, **kwargs)
            try:
                LiteLLMResearchModels._parse('{"approaches": ["private-code"\n', WorkspaceSpecialistResult)
            except LiteLLMRequestError as error:
                raise RejectedModelResponse(error.reason) from error

        self.gateway.invoke.side_effect = rejected
        self.returned_rows((0, 0))
        with self.assertRaises(RejectedModelResponse) as first:
            self.run_metered(self.id)
        self.assertEqual(first.exception.reason, "invalid_json")
        settle = next(q.args[1] for q in self.cursor.execute.call_args_list
                      if "UPDATE ar.objective_model_calls SET actual_tokens" in q.args[0])
        self.assertEqual(settle[:4], (146, 35, 80, "provider"))
        receipt = json.loads(settle[5])
        self.assertIsNone(receipt["output"])
        self.assertEqual(receipt["failure_reason"], "invalid_json")
        self.assertEqual(receipt["json_diagnostic"]["category"], "json_syntax")
        self.assertNotIn("private-code", settle[5])

        self.returned_rows(saved=("a" * 64, receipt))
        with self.assertRaises(RejectedModelResponse) as replay:
            self.run_metered(self.id)
        self.assertEqual(replay.exception.reason, "invalid_json")
        self.gateway.invoke.assert_called_once()
        self.transport.assert_called_once()

    def test_replay_pins_assignment_budget_and_request(self):
        output = {"summary": "saved"}
        envelope = {"assignment": dict(self.request.research_assignment), "output": output,
                    "specialist_budget_sha256": fingerprint(self.policy), "failure_reason": None}
        self.returned_rows(saved=("a" * 64, envelope))
        self.assertIs(self.run_metered(self.id), self.request.structured_contract.model_validate.return_value)
        self.request.structured_contract.model_validate.assert_called_once_with(output)
        self.returned_rows(saved=("a" * 64, envelope))
        self.request.research_assignment["question"] = "A different assignment"
        with self.assertRaisesRegex(OperationMismatchError, "assignment or budget"):
            self.run_metered(self.id)
        self.gateway.invoke.assert_not_called()

    def test_identity_context_and_approval_fail_closed(self):
        with self.assertRaisesRegex(PolicyDeniedError, "specialist identity"):
            self.run_metered(str(uuid4()))
        self.gateway.operation_context_bytes.return_value = 1025
        with self.assertRaisesRegex(ObjectiveModelBudgetExceeded, "context limit"):
            self.run_metered(self.id)
        self.gateway.operation_context_bytes.return_value = 512
        self.returned_rows(payload=self.payload | {"model_budget": {"max_spend_micros": 1000}})
        with self.assertRaisesRegex(OperationMismatchError, "approved objective specialist budget"):
            self.run_metered(self.id)
        self.transport.assert_not_called()

    def test_estimate_only_specialist_route_cannot_spend_under_hard_token_cap(self):
        self.route.charge_class = "verified_zero"
        self.returned_rows()
        with self.assertRaisesRegex(RouteIneligibleError, "verified provider input cap"):
            self.run_metered(self.id)
        self.transport.assert_not_called()

    def test_planner_does_not_consume_per_specialist_budget(self):
        self.request.kind = "plan"
        self.request.research_assignment = None
        self.returned_rows()
        self.assertIs(self.run_metered("plan"), self.result)
        self.assertFalse(any("result->'assignment'->>'id'" in q.args[0]
                             for q in self.cursor.execute.call_args_list))

