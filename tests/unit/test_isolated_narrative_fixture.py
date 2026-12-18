import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.intelligence.model_runtime import ModelRuntimeConfig, build_model_runtime
from research.kernel import Scope
from research.kernel.research_contracts import ObjectiveInterpretation, ObjectiveInterpretationInput, ReviewedObjective
from research.orchestration.objective_plan import interpret_objective
from research.orchestration.objective_research import conduct_objective_study
from tests.e2e.isolated_narrative_fixture import CONSTRAINT, MODEL, OBJECTIVE, SYNTHETIC_KEY, fixed_narrative_completion
from .test_model_runtime import KEY_ENV, NOW, config_dict


class IsolatedNarrativeFixtureTests(TestCase):
    def test_guard_rejects_real_endpoints_credentials_unknown_operations_and_other_studies(self):
        exact_input = {"objective": OBJECTIVE, "constraints": [CONSTRAINT], "requested_method": "auto",
                       "draft_code": False, "require_experiment": False}

        def messages(authored=exact_input, context=None):
            return [{"content": json.dumps({"input": authored, "project_context": context or {}})}]

        base = {"model": MODEL, "api_key": SYNTHETIC_KEY, "response_format": ObjectiveInterpretation,
                "messages": messages()}
        self.assertEqual(fixed_narrative_completion(**base).model, MODEL)
        for overrides in ({"model": "openai/real-route"}, {"api_key": "not-the-fixture-key"},
                          {"api_base": "https://example.invalid"}, {"fallbacks": ["another-route"]}, {"response_format": dict},
                          {"messages": messages(exact_input | {"objective": "Other research"})},
                          {"messages": messages(exact_input | {"draft_code": True})},
                          {"messages": messages(exact_input | {"source_version_ids": [str(uuid4())]})},
                          {"messages": messages(context={"attachment": {"contents": "not allowed"}})}):
            with self.subTest(fields=tuple(overrides)), self.assertRaises(ValueError):
                fixed_narrative_completion(**(base | overrides))

    def test_synthetic_completion_runs_normal_validation_but_labels_a_model_self_check(self):
        config = config_dict()
        for route in (*config["routes"], *config["rate_cards"][0]["routes"]):
            route["model"] = MODEL
        provider = Mock(side_effect=fixed_narrative_completion)
        runtime = build_model_runtime(ModelRuntimeConfig.model_validate(config), environ={KEY_ENV: SYNTHETIC_KEY},
                                      now_fn=lambda: NOW, completion_fn=provider)
        scope = Scope.parse(uuid4(), uuid4())
        planner = next(route for route in runtime.config.routes if route.route_id == runtime.plan_route_id)
        objective = ObjectiveInterpretationInput(objective=OBJECTIVE, constraints=[CONSTRAINT], requested_method="auto",
                                                 draft_code=False, require_experiment=False)
        interpreted = interpret_objective(runtime, planner, objective, scope=scope, operation_key="fixture-preview",
                                          project_context={"project_name": "Isolated Narrative QA"})
        self.assertEqual(interpreted.declared_constraints, [CONSTRAINT])
        self.assertEqual(interpreted.needs, [])
        gather, public = Mock(side_effect=AssertionError("unexpected source lookup")), Mock()
        report = conduct_objective_study(plan_id=uuid4(), plan={"objective": OBJECTIVE, "constraints": [CONSTRAINT],
            "objective_understanding": ReviewedObjective(interpretation=interpreted).model_dump(mode="json")},
            runtime=runtime, gather=gather, collect_public=public, alive=lambda: True,
            call=lambda route, operation, request: runtime.gateway.invoke(route, request, scope=scope,
                operation_key="fixture-" + operation).result,
            budget=SimpleNamespace(max_calls=3, max_iterations=0))
        self.assertIn("three triangles", report["synthesis"]["answer"])
        self.assertEqual(report["synthesis"]["assessment"], "model_self_check")
        self.assertEqual(report["execution_status"], "unverified")
        self.assertFalse(report["experimental_workspaces"])
        self.assertFalse(any(item.get("symbolic_identity") or item["experiment_executed"] for item in report["citation_audit"]))
        gather.assert_not_called()
        public.assert_not_called()
        self.assertEqual(provider.call_count, 4)
        synthesis_request = provider.call_args.kwargs
        messages = synthesis_request["messages"]
        body = json.loads(messages[-1]["content"])
        for invalid in (body | {"evidence": [{"id": "not-fixture", "excerpt": "Unknown project source."}]},
                        body | {"workspace_request": {"generate": True}}):
            unsafe_messages = [*messages[:-1], messages[-1] | {"content": json.dumps(invalid)}]
            with self.assertRaises(ValueError):
                fixed_narrative_completion(**(synthesis_request | {"messages": unsafe_messages}))
