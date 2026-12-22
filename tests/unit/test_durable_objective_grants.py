"""Offline witnesses and admission tests for durable specialist grants."""

from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.intelligence.gateway_errors import (
    ObjectiveModelBudgetExceeded, OperationMismatchError, PolicyDeniedError, RouteIneligibleError,
)
from research.intelligence.usage import UsageLedger
from research.kernel import Scope, fingerprint
from research.kernel.research_contracts import ObjectiveModelBudget
from research.orchestration.objective_research import reasoning_task_id
from research.persistence.objective_model_calls import ObjectiveModelCalls


class LedgerCursor:
    def __init__(self, payload, planner_rows):
        self.payload = payload
        self.planner_rows = planner_rows
        self.grants = {}
        self.parents = {}
        self.operations = {}
        self.fence_alive = True
        self.migrated = True
        self.agent_count, self.agent_tokens = 0, 0
        self.other_active = 0
        self.retryable_failure = None
        self.rowcount = 1
        self.rows = []
        self.write_log = []

    def execute(self, statement, params=()):
        self.rows = []
        if "to_regclass('ar.objective_specialist_grants')" in statement:
            self.rows = [(self.migrated,)]
        elif "WHERE (workspace_id, project_id, plan_id, operation)" in statement and "SELECT request_sha256" in statement:
            saved = self.operations.get(params[-1])
            self.rows = [saved] if saved else []
        elif "SELECT j.payload, r.control_state" in statement:
            self.rows = [(self.payload, "running")] if self.fence_alive else []
        elif "operation IN ('plan','plan:concise')" in statement:
            self.rows = self.planner_rows
        elif "SELECT specialist_id, grant_sha256, grant_record" in statement:
            self.rows = [(UUID(key), pin, record) for key, (pin, record) in self.grants.items()]
        elif "INSERT INTO ar.objective_specialist_grants" in statement:
            self.write_log.append(("grant", params))
            self.grants.setdefault(str(params[3]), (params[6], json.loads(params[7])))
        elif "jsonb_typeof(result->'output')" in statement:
            saved = self.parents.get(params[3])
            self.rows = [saved] if saved and saved[2]["specialist_grant_sha256"] == params[5] else []
        elif "SELECT count(DISTINCT result->'assignment'->>'id')" in statement:
            self.rows = [(self.other_active,)]
        elif "SELECT result->>'failure_reason'" in statement:
            self.rows = [(self.retryable_failure,)] if self.retryable_failure else []
        elif "AND result->'assignment'->>'id' = %s" in statement:
            self.rows = [(self.agent_count, self.agent_tokens)]
        elif "SELECT count(*), coalesce(sum" in statement:
            self.rows = [(1, 100, 0)]
        elif "INSERT INTO ar.objective_model_calls" in statement:
            self.write_log.append(("operation", params))
            self.operations[params[3]] = (params[4], json.loads(params[-1]))
        elif "UPDATE ar.objective_model_calls" in statement:
            self.operations[params[-1]] = self.operations[params[-1]][0], json.loads(params[5])

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


def specialist(role, priority=5, model_tokens=2400, *, profile="research"):
    envelope = {"model_tokens": model_tokens, "model_calls": 1, "context_bytes": 1600}
    return {"role": role, "question": f"How should we investigate {role}?", "profile": profile,
            "resource_request": {"priority": priority, "minimum": envelope, "requested": envelope}}


class DurableObjectiveGrantsTests(TestCase):
    def setUp(self):
        self.scope, self.plan_id = Scope.parse(uuid4(), uuid4()), uuid4()
        self.spec = specialist("Methods")
        self.parent_id = reasoning_task_id(self.plan_id, 0)
        self.child_id = reasoning_task_id(self.plan_id, 1)
        self.payload = {"model_execution": "approved_budget", "model_budget": {
            "max_calls": 6, "max_tokens": 12000, "max_spend_micros": 1000, "max_iterations": 1,
            "specialist_budget": {"max_calls": 2, "max_tokens": 6000, "max_active": 1, "durable_grants": True},
        }}
        self.budget = ObjectiveModelBudget.from_job(self.payload)
        plan = {"title": "Fenced objective", "interpretation": "Examine methods.",
                "questions": ["Which method?"], "success_criteria": ["Same substrate"], "specialists": [self.spec]}
        self.cursor = LedgerCursor(self.payload, [("plan", "a"*64, plan, True)])
        self.transport = Mock()
        self.result = Mock()
        self.result.model_dump.return_value = {"summary": "completed"}
        gateway = Mock()
        gateway.operation_digest.return_value = "c"*64
        gateway.operation_context_bytes.return_value = 1000
        runtime = SimpleNamespace(gateway=gateway, ledger=UsageLedger(), local_development=False,
                                  model_profiles={"research": "approved-model", "reasoning": "other-model"},
                                  specialist_route_by_logical_model={"approved-model": "specialist", "other-model": "other"})
        self.runtime = runtime
        self.provider_input_max = 1100
        self.output_allowance = 1000

        @contextmanager
        def transaction():
            yield self.cursor

        def dispatch(route_id, request, *, scope, operation_key, admit_operation):
            admit_operation(SimpleNamespace(charge_class="metered", provider="approved"), Mock(version="card"),
                            None, 700, 30)
            self.transport()
            runtime.ledger.record("specialist", "approved-model", 500, 350, "provider", provider_charge_micros=20)
            return SimpleNamespace(result=self.result)

        gateway.invoke.side_effect = dispatch
        job = SimpleNamespace(id=uuid4(), fencing_token=8, payload=self.payload)
        self.calls = ObjectiveModelCalls(SimpleNamespace(_transaction=transaction), self.scope,
                                         self.plan_id, job, "owner", runtime, metered_enabled=True)
        self.assignment = self.assign(self.parent_id, self.spec)

    @staticmethod
    def assign(key, spec, *, parent=None, iteration=0):
        return {field: spec[field] for field in ("role", "question", "profile")} | {
            "id": key, "parent_id": parent, "iteration": iteration, "creation_reason": "Test assignment.",
        }

    def invoke(self, assignment=None, operation=None, route="specialist"):
        assignment = assignment or self.assignment
        request = SimpleNamespace(kind="specialist", structured_input="{}", output_allowance=self.output_allowance,
                                  research_assignment=assignment, structured_contract=Mock())
        request.structured_contract.model_validate.side_effect = lambda value: value
        with (
            patch("research.persistence.objective_model_calls.require_metered_objective_rate",
                  return_value=(uuid4(), self.provider_input_max)),
            patch("research.persistence.objective_model_calls.price_quote", return_value=80),
            patch("research.persistence.objective_model_calls.lock_request_token_windows", return_value=()),
        ):
            return self.calls.invoke(route, operation or assignment["id"], request)

    def test_initial_scope_is_independently_pinned_before_dispatch(self):
        self.assertIs(self.invoke(), self.result)
        self.transport.assert_called_once()
        self.assertEqual([entry[0] for entry in self.cursor.write_log], ["grant", "operation"])
        pin, record = self.cursor.grants[self.parent_id]
        self.assertEqual(pin, fingerprint(record))
        self.assertEqual(record["scope"], [str(self.scope.workspace_id), str(self.scope.project_id), str(self.plan_id)])
        self.assertEqual(record["resources"]["model_tokens"], 2400)
        self.assertEqual(record["resources"]["tool_calls"], 0)
        self.assertEqual(record["resources"]["workspace_bytes"], 0)
        self.assertEqual(record["resources"]["execution_seconds"], 0)
        self.assertEqual(self.cursor.operations[self.parent_id][1]["specialist_grant_sha256"], pin)

    def test_different_role_route_or_scope_cannot_substitute_for_planner_authority(self):
        with self.assertRaisesRegex(PolicyDeniedError, "no durable reasoning grant"):
            self.invoke(self.assignment | {"question": "Injected"})
        with self.assertRaisesRegex(RouteIneligibleError, "route differs"):
            self.invoke(route="other")
        wrong = self.assign(reasoning_task_id(uuid4(), 0), self.spec)
        with self.assertRaisesRegex(PolicyDeniedError, "specialist identity"):
            self.invoke(wrong)
        self.assertEqual(self.cursor.grants, {})
        self.transport.assert_not_called()

    def test_provider_worst_case_and_exact_context_must_fit_assigned_grant(self):
        self.provider_input_max = 1600
        with self.assertRaisesRegex(ObjectiveModelBudgetExceeded, "specialist call or token") as caught:
            self.invoke()
        self.assertEqual(caught.exception.gate.value, "specialist_tokens")
        self.provider_input_max = 1100
        self.runtime.gateway.operation_context_bytes.return_value = 1700
        with self.assertRaisesRegex(ObjectiveModelBudgetExceeded, "durable reasoning grant"):
            self.invoke()
        self.transport.assert_not_called()

    def test_concise_retry_without_prior_failure_cannot_dispatch(self):
        with self.assertRaisesRegex(PolicyDeniedError, "settled, retryable response"):
            self.invoke(operation=self.parent_id + ":concise")
        self.transport.assert_not_called()

    def test_outstanding_admitted_specialist_keeps_its_active_slot(self):
        self.cursor.other_active = 1
        with self.assertRaisesRegex(ObjectiveModelBudgetExceeded, "active specialist slots"):
            self.invoke()
        self.transport.assert_not_called()

    def test_immutable_replay_requires_same_grant_and_active_fence(self):
        self.invoke()
        self.assertEqual(self.invoke(), {"summary": "completed"})
        self.assertEqual(self.transport.call_count, 1)
        self.cursor.fence_alive = False
        with self.assertRaisesRegex(RouteIneligibleError, "no active"):
            self.invoke()
        self.cursor.fence_alive = True
        self.cursor.operations[self.parent_id][1]["specialist_grant_sha256"] = "0" * 64
        with self.assertRaisesRegex(OperationMismatchError, "differs from its durable grant"):
            self.invoke()

    def test_adaptive_child_requires_parent_witness_and_reuses_its_bounds(self):
        self.invoke()
        proposed = {"role": "Followup", "question": "Check alternate explanations.", "profile": "research"}
        child = self.assign(self.child_id, proposed, parent=self.parent_id, iteration=1)
        with self.assertRaisesRegex(PolicyDeniedError, "parent must have"):
            self.invoke(child)
        parent_pin = self.cursor.grants[self.parent_id][0]
        self.cursor.parents[self.parent_id] = (self.parent_id, "d"*64, {
            "specialist_grant_sha256": parent_pin, "output": {"followup": proposed},
        })
        self.assertIs(self.invoke(child), self.result)
        pin, record = self.cursor.grants[self.child_id]
        self.assertEqual(pin, fingerprint(record))
        self.assertEqual(record["assignment"]["parent_id"], self.parent_id)
        self.assertEqual(record["resources"]["model_tokens"], 2400)

    def test_missing_migration_or_unsettled_planner_fails_closed(self):
        self.cursor.migrated = False
        with self.assertRaisesRegex(RouteIneligibleError, "not been migrated"):
            self.invoke()
        self.cursor.migrated = True
        operation, request, evidence, _ = self.cursor.planner_rows[0]
        self.cursor.planner_rows = [(operation, request, evidence, False)]
        with self.assertRaisesRegex(PolicyDeniedError, "settled objective planner proposal"):
            self.invoke()
        self.transport.assert_not_called()



class ReviewedBuilderCheckpointVersionTests(TestCase):
    def test_legacy_and_versioned_checkpoints_replay_without_crossing_versions(self):
        from langgraph.checkpoint.memory import InMemorySaver

        from research.orchestration.objective_research import checkpointed_objective_study

        params = dict(plan_id=uuid4(), plan={"objective": "Review the proof"},
                      plan_sha256="a" * 64, share_findings=0, alive=lambda: True)
        receipt = {"research_status": "reviewed"}
        legacy, versioned = {}, {"reviewed_builder_prompt_version": 1}
        for stored, changed in ((legacy, versioned), (versioned, legacy)):
            with self.subTest(stored=stored):
                saver = InMemorySaver()
                with patch("research.orchestration.objective_research.conduct_objective_study",
                           return_value=receipt) as conduct:
                    self.assertEqual(checkpointed_objective_study(saver, "builder", **params, **stored), receipt)
                    self.assertEqual(checkpointed_objective_study(saver, "builder", **params, **stored), receipt)
                    with self.assertRaisesRegex(ValueError, "checkpoint or plan"):
                        checkpointed_objective_study(saver, "builder", **params, **changed)
                    conduct.assert_called_once()
