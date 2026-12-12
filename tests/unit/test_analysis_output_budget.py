from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from research.intelligence.gateway import STRUCTURED_SPECIALIST_MAX_OUTPUT_TOKENS
from research.kernel.research_contracts import ObjectiveModelBudget
from research.orchestration.objective_research import (
    ObjectiveProposal, SpecialistResult, conduct_objective_study,
)


class AnalysisOutputBudgetTests(TestCase):
    def allowances(self, budget, policy="shared-v1"):
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                  specialist_route_by_logical_model={"research": "specialist"})
        proposal = ObjectiveProposal.model_validate({
            "title": "Comparison", "interpretation": "Compare alternatives.",
            "questions": ["Which fits?"], "success_criteria": ["Measure cost"],
            "specialists": [{"role": role, "question": "Analyze " + role, "profile": "research"}
                            for role in ("cost", "latency")],
        })
        finding = SpecialistResult.model_validate({"open_questions": [], "approaches": [
            {"title": "A", "hypothesis": "Lower fixed cost", "proposed_test": "Measure cost", "claims": []},
        ]})
        outputs = []

        def call(route, operation, request):
            if route == "planner":
                return proposal
            outputs.append(request.output_allowance)
            return finding

        conduct_objective_study(plan_id=uuid4(), plan={"objective": "Compare options"}, runtime=runtime,
                                call=call, gather=lambda *_: [], alive=lambda: True, budget=budget,
                                analysis_output_policy=policy)
        return outputs

    def test_specialists_share_run_budget_and_obey_route_limit(self):
        self.assertEqual(self.allowances(ObjectiveModelBudget(max_tokens=24_000, max_iterations=0)), [4000, 4000])
        self.assertEqual(self.allowances(ObjectiveModelBudget(max_tokens=12_000, max_iterations=0)), [2000, 2000])
        self.assertEqual(self.allowances(ObjectiveModelBudget(max_calls=2)), [STRUCTURED_SPECIALIST_MAX_OUTPUT_TOKENS])

    def test_resume_keeps_old_allowance_pinned_into_operation_hashes(self):
        self.assertEqual(self.allowances(ObjectiveModelBudget(max_calls=2), policy=None), [2400])
