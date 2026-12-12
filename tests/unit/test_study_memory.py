import json
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from research.api.objective_report import objective_summary
from research.intelligence.gateway_errors import RejectedModelResponse
from research.kernel import fingerprint
from research.kernel.research_contracts import ObjectiveModelBudget
from research.knowledge.project_evidence import ProjectEvidenceUnavailable
from research.orchestration.objective_research import (
    ObjectiveProposal, SpecialistResult, checkpointed_objective_study, conduct_objective_study,
)


class StudyMemoryTests(TestCase):
    def setUp(self):
        self.requests = []
        self.source = {"id": "paper", "version_id": str(uuid4()), "excerpt": "A passage on the first sample."}
        self.params = dict(plan_id=uuid4(), plan={"objective": "Evaluate the process",
            "prior_evidence": {"outcome": "inconclusive", "evidence": "static", "receipt_sha256": "a"*64,
                               "private": "never include"}},
            runtime=SimpleNamespace(plan_route_id="planner", model_profiles={"research": "test"},
                                    specialist_route_by_logical_model={"test": "specialist"}),
            call=self.call, gather=lambda *_: [self.source], alive=lambda: True, share_findings=True)

    def call(self, route, operation, request):
        payload = json.loads(request.structured_input)
        if route == "planner":
            return ObjectiveProposal.model_validate({
                "title": "Study", "interpretation": "Review evidence", "questions": ["Is it stable?"],
                "success_criteria": ["Stability"],
                "specialists": [{"profile": "research", "role": name, "question": name + " review"}
                                for name in ("First", "Second")]})
        self.requests.append(payload)
        role = payload["specialist"]["role"]
        return SpecialistResult.model_validate({"approaches": [{
            "title": role, "hypothesis": "The result is not stable." if role == "Second" else "The result is stable.",
            "claims": [{"evidence_id": "paper", "quote": self.source["excerpt"], "claim": "Recorded"}],
            "proposed_test": "Repeat measurement", "prototype": "never include"}],
            "open_questions": ["Is it reproducible?"]})

    def test_handoff_is_deterministic_auditable_and_not_a_vote(self):
        first = conduct_objective_study(**self.params)
        memory = first["shared_memory"]
        self.assertEqual(len(self.requests), 3)
        for row in self.requests[:2]:
            self.assertNotIn("shared_memory", row)
            self.assertEqual(row["prior_outcome"]["outcome"], "inconclusive")
        sent = self.requests[-1]["shared_memory"]
        self.assertNotIn("never include", json.dumps(self.requests))
        self.assertEqual([item["role"] for item in sent], ["First", "Second"])
        self.assertTrue(all(item["disputed"] for item in sent))
        self.assertEqual(memory["handoffs"][0]["entry_ids"], [item["id"] for item in sent])
        self.assertEqual(memory["entries"][0]["matched_sources"][0]["version_id"], self.source["version_id"])
        self.assertEqual(first["research_status"], "partial")
        self.assertIn("conflicting", objective_summary(first, None)["next_step"])
        self.assertEqual(memory["sha256"], fingerprint({k: v for k, v in memory.items() if k != "sha256"}))
        self.assertEqual(memory, conduct_objective_study(**self.params)["shared_memory"])
        self.assertNotEqual(memory, conduct_objective_study(**(self.params | {"plan_id": uuid4()}))["shared_memory"])

    def test_directional_conflicts_require_the_same_context(self):
        from research.orchestration.study_memory import _opposes
        self.assertTrue(_opposes("Caching increases latency.", "Caching reduces latency."))
        self.assertFalse(_opposes("Caching increases latency.", "Caching reduces cost."))
        self.assertFalse(_opposes("Caching increases latency.", "Caching increases latency."))
        self.assertFalse(_opposes("Caching is useful.", "Caching is not always useful."))

    def test_retired_evidence_stops_before_peer_handoff(self):
        with self.assertRaises(ProjectEvidenceUnavailable):
            conduct_objective_study(**self.params, validate_memory_sources=lambda _: len(self.requests) < 2)
        self.assertEqual(len(self.requests), 2)

    def test_legacy_request_preserves_previous_prompt(self):
        result = conduct_objective_study(**(self.params | {"share_findings": False}))
        self.assertNotIn("shared_memory", result)
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("prior_outcome", self.requests[0])

    def test_changed_source_and_zero_iteration_budget(self):
        self.params.update(budget=ObjectiveModelBudget(max_iterations=0),
            gather=lambda index, _: [self.source | {"version_id": str(index)}])
        result = conduct_objective_study(**self.params)
        self.assertEqual(result["shared_memory"]["conflicts"][0]["kind"], "source_changed")
        self.assertEqual(len(self.requests), 2)

    def test_terminal_replay_refuses_retired_sources(self):
        saver = InMemorySaver()
        live = True
        def run():
            return checkpointed_objective_study(saver, "project:study", **self.params,
                                                validate_project_evidence=lambda _: live)
        self.assertEqual(run()["shared_memory"], run()["shared_memory"])
        live = False
        with self.assertRaises(ProjectEvidenceUnavailable):
            run()
        self.assertEqual(len(self.requests), 3)

    def test_terminal_replay_rejects_wrong_plan(self):
        saver = InMemorySaver()
        checkpointed_objective_study(saver, "pinned", **self.params, validate_project_evidence=lambda _: True)
        self.params["plan_id"] = uuid4()
        with self.assertRaisesRegex(ValueError, "checkpoint or plan"):
            checkpointed_objective_study(saver, "pinned", **self.params, validate_project_evidence=lambda _: True)
        self.assertEqual(len(self.requests), 3)

    def test_claim_disagreement_is_preserved_when_hypotheses_agree(self):
        def call(route, operation, request):
            result = self.call(route, operation, request)
            if route != "planner":
                approach = result.approaches[0]
                opposing = approach.title == "Second"
                claim = approach.claims[0].model_copy(update={
                    "claim": "The cost increases." if opposing else "The cost decreases."})
                approach = approach.model_copy(update={"claims": [claim], "hypothesis": "Further testing is needed."})
                return result.model_copy(update={"approaches": [approach]})
            return result
        result = conduct_objective_study(**(self.params | {"call": call}))
        self.assertEqual(result["shared_memory"]["conflicts"][0]["statements"],
                         ["The cost decreases.", "The cost increases."])
        self.assertEqual(self.requests[-1]["shared_memory"][0]["disputed_claim"], "The cost decreases.")

    def test_concise_retry_never_audits_dropped_evidence(self):
        def retry(route, operation, request):
            if route != "planner" and not operation.endswith(":concise"):
                raise RejectedModelResponse("output_truncated")
            return self.call(route, operation, request)
        self.params.update(call=retry, budget=ObjectiveModelBudget(max_iterations=0),
            gather=lambda *_: [{"id": n, "excerpt": "Something else"} for n in ("a", "b")] + [self.source])
        receipt = conduct_objective_study(**self.params)
        self.assertTrue(all(not item["matching_quotes"] for item in receipt["citation_audit"]))
        self.assertTrue(all(not item["matched_sources"] for item in receipt["shared_memory"]["entries"]))

    def test_second_approach_drives_followup(self):
        def call(route, operation, request):
            result = self.call(route, operation, request)
            if route != "planner" and result.approaches[0].title == "First":
                other = result.approaches[0].model_copy(update={"title": "Other", "hypothesis": "Different."})
                return result.model_copy(update={"approaches": [other, *result.approaches]})
            return result
        conduct_objective_study(**(self.params | {"call": call}))
        self.assertIn("Reassess First", self.requests[-1]["specialist"]["question"])

    def test_retirement_between_attempts_prevents_retry(self):
        live = True
        def call(route, operation, request):
            nonlocal live
            if route != "planner" and "shared_memory" in json.loads(request.structured_input):
                self.assertTrue(live)
                live = False
                raise RejectedModelResponse("output_truncated")
            return self.call(route, operation, request)
        with self.assertRaises(ProjectEvidenceUnavailable):
            conduct_objective_study(**(self.params | {"call": call}), validate_memory_sources=lambda _: live)
        self.assertFalse(live)
