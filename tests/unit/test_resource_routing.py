import json
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from research.kernel.research_contracts import ObjectiveModelBudget, ResearchAgentActivity
from research.orchestration.objective_research import (
    InvestigationMethod,
    SpecialistResult,
    checkpointed_objective_study,
)
from research.orchestration.resource_routing import prioritize_sources

from .test_requirement_evidence import passage, plan


class RoutingTests(TestCase):
    def test_pinned_document_cannot_be_replaced_by_a_different_version(self):
        from unittest.mock import patch
        from research.knowledge.project_evidence import ProjectEvidenceUnavailable, selected_source_excerpts
        from research.kernel.research_contracts import StudyAttachments

        version = uuid4()
        with self.assertRaises(ValueError):
            StudyAttachments(source_version_ids=[version, version])
        hit = SimpleNamespace(source_version_id=version, name="Study", chunk_id="chunk", excerpt="본문" * 600)
        with patch("research.knowledge.project_evidence.search_project_sources", return_value=[hit]) as lookup:
            rows = selected_source_excerpts(None, None, object(), "question", [str(version)])
            self.assertEqual(rows[0]["version_id"], str(version))
            self.assertEqual(len(rows[0]["excerpt"]), 900)
            self.assertEqual(lookup.call_args.kwargs["source_id"], version)
            with self.assertRaises(ProjectEvidenceUnavailable):
                selected_source_excerpts(None, None, object(), "question", [uuid4()])

    def test_prepared_dataset_requires_matching_server_receipt_and_evaluator(self):
        from research.evaluation.dataset_discovery import discovery_digest, noaa_monthly_co2, verified_dataset_label
        from research.orchestration.resource_routing import prepared_dataset_needs

        adapter = noaa_monthly_co2
        label = verified_dataset_label(discovery_digest(adapter, adapter.SOURCE))
        self.assertIsNone(verified_dataset_label("a" * 64))
        dataset = {"version_id": str(uuid4()), "name": adapter.NAME}
        study = {"development_dataset": dataset, "approved_python_package_selector": {"id": "approved"}}
        needs = [SimpleNamespace(resource=resource, purpose="Build features", kind=kind) for resource, kind in (
            ("Public NOAA monthly average Mauna Loa CO2 dataset", "development_dataset"),
            ("NOAA Mauna Loa CO2 dataset", "literature"),
            ("NOAA Mauna Loa CO dataset", "development_dataset"),
            ("NOAA Mauna Loa CO2 test dataset", "development_dataset"),
        )]
        self.assertFalse(prepared_dataset_needs(needs, study))
        dataset["verified_source"] = label
        self.assertEqual(prepared_dataset_needs(needs, study), {0})
        self.assertFalse(prepared_dataset_needs(needs, {"development_dataset": dataset}))

    def test_prepared_label_match_is_not_proof_of_satisfied_data_constraint(self):
        from research.orchestration.resource_routing import prepared_dataset_needs

        need = SimpleNamespace(
            kind="development_dataset", resource="Orchid temperature dataset",
            purpose="Use only the 2010 release, not the 2020 release.", required=True,
        )
        study = {
            "development_dataset": {"version_id": str(uuid4()),
                                    "verified_source": "Orchid temperature dataset 2020"},
            "approved_python_package_selector": {"id": "approved"},
        }
        # Characterize the label heuristic, not valid satisfaction: it cannot
        # justify dropping an evidence follow-up that checks the release.
        self.assertEqual(prepared_dataset_needs([need], study), {0})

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
            if operation == "synthesis":
                return {"answer": "Recovery is possible, subject to review of the supplied evidence.",
                        "reasoning": ["The specialists reviewed the available passages."],
                        "limitations": ["No independent recovery test was run."],
                        "criterion_verdicts": [
                            {"criterion_index": index, "verdict": "uncertain", "reason": "Requires evidence review."}
                            for index, _ in enumerate(data["criteria"])]}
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
        self.assertEqual(len(requests), 5)
        self.assertEqual(first["synthesis"]["assessment"], "model_self_check")
        self.assertEqual({row["id"] for row in requests["synthesis"]["evidence"]}, set(names))
        for row in first["specialists"]:
            prompt = requests[row["id"]]
            assignment = {k: v for k, v in row.items() if k not in {"evidence", "approaches", "open_questions"}}
            activity = ResearchAgentActivity.model_validate(assignment | {"status": "dispatching"})
            self.assertEqual(activity.assigned_resources, prompt["resource_focus"])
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

    def test_revise_from_development_only_then_confirm_without_retrieving_labels(self):
        study = plan(("Provided labeled decision cases", True)) | {"objective": "Improve a threshold"}
        def cases(offset):
            return [{"features": {"size": n}, "expected": n >= 3}
                    for n in (-10-offset, -2-offset, 3+offset, 10+offset)]
        study["decision_benchmark"] = {
            "baseline": {"feature": "size", "minimum": 10, "at_or_above": True},
            "cases": cases(0), "validation_cases": cases(1), "holdout_cases": cases(2)}
        calls = []
        def invoke(route, operation, request):
            data = json.loads(request.structured_input)
            calls.append(data)
            self.assertNotIn("expected", data["experiment"])
            self.assertNotIn("holdout_cases", request.structured_input)
            if route == "planner":
                self.assertEqual(data["resource_matches"][0]["status"], "evaluator_input")
                return InvestigationMethod.model_validate({
                    "title": "Compare", "interpretation": "Compare rules", "methodology": "Count successes",
                    "questions": ["Which threshold?"], "success_criteria": ["Improve accuracy"],
                    "specialists": [{"role": "Reviewer", "profile": "research", "question": "Check size"}]})
            return SpecialistResult.model_validate({"approaches": [{
                "title": "Rule", "hypothesis": "Accuracy increases.", "claims": [],
                "decision_expression": "size >= 10" if len(calls) == 2 else "size >= 3",
                "proposed_test": "Score cases"}], "open_questions": []})
        receipt = checkpointed_objective_study(InMemorySaver(), "adaptive",
            plan_id=uuid4(), plan=study, share_findings=2, evidence_revision=True,
            runtime=SimpleNamespace(plan_route_id="planner", model_profiles={"research": "test"},
                                    specialist_route_by_logical_model={"test": "specialist"}),
            call=invoke, gather=lambda *_: self.fail("unexpected search"), alive=lambda: True,
            collect_public=lambda: self.fail("unexpected public retrieval"),
            budget=ObjectiveModelBudget(max_iterations=2), validate_project_evidence=lambda _: True)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1]["earlier_audit"][0]["development"]["candidate_correct"], 3)
        self.assertEqual(receipt["experiment_selection"]["status"], "confirmed_decision_improvement")
        self.assertEqual(receipt["resource_matches"][0]["status"], "evaluator_input")
        self.assertEqual(receipt["resource_gaps"], [])
