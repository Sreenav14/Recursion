"""Opt-in planner resource grants, exercised without a provider or database."""

import json
from threading import Lock
from time import sleep
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4, uuid5

from research.intelligence.gateway_errors import RejectedModelResponse
from research.kernel.research_contracts import ObjectiveModelBudget
from research.orchestration.objective_research import conduct_objective_study


def assignment(role, priority, *, tokens=600, calls=1, context=4500):
    size = {"model_tokens": tokens, "model_calls": calls, "context_bytes": context}
    return {"role": role, "question": f"How should we investigate {role}?", "profile": "research",
            "resource_request": {"priority": priority, "minimum": size, "requested": size}}


class ObjectiveReasoningAllocationTests(TestCase):
    def setUp(self):
        self.plan_id = uuid4()
        self.specialist_calls = []
        self.admitted = []
        self.active = 0
        self.peak_active = 0
        self.lock = Lock()
        self.reject = False
        gateway = SimpleNamespace(operation_context_bytes=lambda _route, req:
                                  len(req.structured_input.encode("utf-8")) + 1000)
        self.runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "small"},
                                       specialist_route_by_logical_model={"small": "research"}, gateway=gateway)
        self.sources = []

    def budget(self, **changes):
        return ObjectiveModelBudget.model_validate({
            "max_calls": 6, "max_tokens": 12_000, "max_iterations": 0,
            "specialist_budget": {"max_calls": 2, "max_tokens": 4000, "max_context_bytes": 7000, "max_active": 1},
        } | changes)

    def conduct(self, specialists, *, budget=None):
        def call(route, operation, request):
            payload = json.loads(request.structured_input)
            if route == "planner":
                self.assertIn("reasoning_request_instruction", payload)
                return request.structured_contract.model_validate({
                    "title": "Bounded experiment", "interpretation": "Compare under an approved objective.",
                    "questions": ["Which approach works?"], "success_criteria": ["Measurable evidence"],
                    "specialists": specialists,
                })
            with self.lock:
                self.active += 1
                self.peak_active = max(self.active, self.peak_active)
                self.specialist_calls.append((operation, request, payload))
            try:
                sleep(0.004)
                if self.reject:
                    raise RejectedModelResponse("invalid_json")
                self.admitted.append(operation)
                return request.structured_contract.model_validate({
                    "approaches": [{"title": "Proposed approach", "hypothesis": "Compare measured performance.",
                                    "proposed_test": "Design a controlled test.", "claims": []}],
                    "open_questions": [],
                })
            finally:
                with self.lock:
                    self.active -= 1

        return conduct_objective_study(
            plan_id=self.plan_id, plan={"objective": "Design a bounded study"}, runtime=self.runtime, call=call,
            gather=lambda *_: self.sources, alive=lambda: True, budget=budget or self.budget(),
        )

    def identity(self, index):
        return str(uuid5(self.plan_id, f"objective-specialist:{index}"))

    def test_planner_priorities_select_exact_assignments_before_dispatch(self):
        result = self.conduct([assignment("low", 1), assignment("high", 10)], budget=self.budget(max_calls=2))
        allocation = result["local_reasoning_allocation"]
        granted = allocation["granted"]
        self.assertEqual([grant["specialist_id"] for grant in granted], [self.identity(1)])
        self.assertEqual(allocation["deferred"], [self.identity(0)])
        self.assertEqual(allocation["authority"], "local_planning_only")
        self.assertEqual(allocation["plan_id"], str(self.plan_id))
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(self.admitted, [self.identity(1)])
        self.assertEqual((granted[0]["workspace_bytes"], granted[0]["tool_calls"], granted[0]["execution_seconds"]),
                         (0, 0, 0))
        self.assertEqual(self.specialist_calls[0][1].output_allowance, 600)

    def test_context_uses_route_measurement_and_only_records_sent_evidence(self):
        self.sources = [{"id": "keep", "excerpt": "short text"}, {"id": "drop", "excerpt": "b" * 2100}]
        result = self.conduct([assignment("science", 5, context=3300), assignment("audit", 6, context=3300)])
        self.assertEqual(self.peak_active, 1)
        for _, request, payload in self.specialist_calls:
            measured = self.runtime.gateway.operation_context_bytes("research", request)
            self.assertLessEqual(measured, 3300)
            self.assertEqual([row["id"] for row in payload["evidence"]], ["keep"])
        for specialist in result["specialists"]:
            self.assertEqual([row["id"] for row in specialist["evidence"]], ["keep"])

    def test_smaller_call_grant_blocks_retry_before_transport(self):
        self.reject = True
        result = self.conduct([assignment("review", 1, calls=1)])
        self.assertEqual(len(self.specialist_calls), 1)
        self.assertEqual(result["specialist_failures"][0]["failure_reason"], "model_budget_reached")
        self.assertEqual(result["local_reasoning_allocation"]["granted"][0]["requests"], 1)

    def test_followup_inherits_reasoning_demands_under_remaining_pool(self):
        result = self.conduct([assignment("methods", 8)], budget=self.budget(max_calls=3, max_iterations=1))
        self.assertEqual(self.admitted, [self.identity(0), self.identity(1)])
        self.assertEqual(result["specialists"][1]["parent_id"], self.identity(0))
        self.assertEqual(result["specialists"][1]["iteration"], 1)
        self.assertEqual({g["specialist_id"] for g in result["local_reasoning_allocation"]["granted"]},
                         {self.identity(0), self.identity(1)})

    def test_impossible_required_context_never_dispatches(self):
        result = self.conduct([assignment("audit", 6, context=100)])
        self.assertEqual(self.specialist_calls, [])
        self.assertEqual(result["specialist_failures"][0]["failure_reason"], "model_budget_reached")
        self.assertEqual(result["local_reasoning_allocation"]["granted"][0]["requests"], 0)

