import json
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from research.kernel.research_contracts import ObjectiveModelBudget
from research.orchestration.objective_research import (
    InvestigationMethod,
    SpecialistResult,
    checkpointed_objective_study,
)
from research.orchestration.resource_routing import prioritize_sources

from .test_requirement_evidence import passage, plan


class RoutingTests(TestCase):
    def test_assigned_sources_precede_unrelated_hits_preserving_caps(self):
        internal = [{"id": i} for i in "abcd"]
        public = [{"id": "public"}]
        rows = [{"source_ids": ["d", "b"]}, {"source_ids": ["c"]}]
        chosen = prioritize_sources([0, 1], rows, internal, public)
        self.assertEqual([item["id"] for item in chosen], ["d", "c", "public"])

    def test_routes_project_needs_and_replays_without_extra_calls(self):
        names = ["Orchid recovery", "Zephyr durability", "Violet throughput"]
        study = plan(*[(name, True) for name in names]) | {"objective": "Compare recovery mechanisms"}
        requests = {}
        sources = [passage(name + " experiment results") | {"id": name} for name in names]
        def invoke(route, operation, request):
            data = json.loads(request.structured_input)
            requests[operation] = data
            if route == "planner":
                return InvestigationMethod.model_validate({
                    "title": "Recovery", "interpretation": "Compare designs", "methodology": "Audit results",
                    "questions": ["Is recovery reliable?"], "success_criteria": ["Explain recovery"],
                    "specialists": [{"role": role, "profile": "research", "question": "Check " + role}
                                    for role in reversed(names)]
                })
            return SpecialistResult.model_validate({"approaches": [{
                "title": "Check", "hypothesis": "Recovery is possible.", "claims": [],
                "proposed_test": "Repeat measurement"}], "open_questions": []})
        saver = InMemorySaver()
        params = dict(plan_id=uuid4(), plan=study, share_findings=2,
                      runtime=SimpleNamespace(plan_route_id="planner", model_profiles={"research": "test"},
                                              specialist_route_by_logical_model={"test": "specialist"}),
                      call=invoke, gather=lambda *_: sources, alive=lambda: True,
                      budget=ObjectiveModelBudget(max_iterations=0), validate_project_evidence=lambda _: True)
        first = checkpointed_objective_study(saver, "routing", **params)
        self.assertEqual(len(requests), 4)
        for row in first["specialists"]:
            prompt = requests[row["id"]]
            self.assertEqual(prompt["resource_focus"], [row["role"]])
            self.assertEqual(prompt["evidence"][0]["id"], row["role"])
        for match in first["resource_matches"]:
            self.assertEqual(len(match["assigned_to"]), 1)
            self.assertIn(match["assigned_to"][0], match["reviewed_by"])
        requests.clear()
        self.assertEqual(first, checkpointed_objective_study(saver, "routing", **params))
        self.assertFalse(requests)
        with self.assertRaisesRegex(ValueError, "version"):
            checkpointed_objective_study(saver, "routing", **(params | {"share_findings": 1}))
