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
    ObjectiveProposal,
    SpecialistResult,
    checkpointed_objective_study,
    conduct_objective_study,
)
from research.orchestration.study_memory import _opposes, _resolve_accuracy, validate_resolutions


class StudyMemoryTests(TestCase):
    def setUp(self):
        self.requests = []
        self.source = {"id": "paper", "version_id": str(uuid4()), "excerpt": "A passage on the first sample."}
        self.params = {"plan_id": uuid4(), "plan": {"objective": "Evaluate the process",
            "prior_evidence": {"outcome": "inconclusive", "evidence": "static", "receipt_sha256": "a"*64,
                               "private": "never include"}},
            "runtime": SimpleNamespace(plan_route_id="planner", model_profiles={"research": "test"},
                                    specialist_route_by_logical_model={"test": "specialist"}),
            "call": self.call, "gather": lambda *_: [self.source], "alive": lambda: True, "share_findings": True}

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

    def test_unseen_studies_retain_distinct_handoffs_under_utf8_context_cap(self):
        from research.agents.resource_allocation import pack_agent_context

        saver = InMemorySaver()
        cases = (
            ("math", "Compare two proof strategies for a finite lattice identity.",
             "Do not write code; preserve the symbol λ.", ("Order theorist", "Proof critic"),
             "The lattice argument is complete.", "The lattice argument is not complete."),
            ("operations", "Compare two nondestructive ways to inventory a paper archive.",
             "Do not move records; preserve the identifier 棚.", ("Archive analyst", "Records conservator"),
             "The archive sampling plan is sufficient.", "The archive sampling plan is not sufficient."),
        )
        foreign_roles = {case[0]: set(cases[1 - index][3]) for index, case in enumerate(cases)}

        for key, objective, constraint, roles, positive, negative in cases:
            with self.subTest(study=key):
                requests = []
                source = {"id": "source", "version_id": str(uuid4()), "excerpt": f"Recorded {key} example."}

                def call(route, operation, request):
                    payload = json.loads(request.structured_input)
                    if route == "planner":
                        return ObjectiveProposal.model_validate({
                            "title": key, "interpretation": objective, "questions": [objective],
                            "success_criteria": [constraint],
                            "specialists": [{"profile": "research", "role": role, "question": objective}
                                            for role in roles],
                        })
                    requests.append(payload)
                    role = payload["specialist"]["role"]
                    return SpecialistResult.model_validate({
                        "approaches": [{"title": role, "hypothesis": negative if role == roles[1] else positive,
                                        "claims": [{"evidence_id": "source", "quote": source["excerpt"],
                                                    "claim": "A recorded example."}],
                                        "proposed_test": "Compare both arguments."}],
                        "open_questions": ["What is missing?"],
                    })

                params = self.params | {"plan_id": uuid4(), "call": call,
                    "plan": {"objective": objective, "constraints": [constraint]},
                    "gather": lambda *_: [source]}
                result = checkpointed_objective_study(saver, key, **params, validate_project_evidence=lambda _: True)
                self.assertEqual(len(requests), 3)
                initial = {row["specialist"]["role"] for row in requests[:-1]}
                self.assertEqual(initial, set(roles))
                self.assertTrue(all("shared_memory" not in row for row in requests[:-1]))
                prompt = requests[-1]
                memory = prompt["shared_memory"]
                self.assertEqual({entry["role"] for entry in memory}, set(roles))
                self.assertTrue({entry["role"] for entry in memory}.isdisjoint(foreign_roles[key]))
                self.assertEqual({pin["version_id"] for entry in memory for pin in entry["matched_sources"]},
                                 {source["version_id"]})
                self.assertEqual(prompt["objective"], objective)
                self.assertEqual(prompt["constraints"], [constraint])

                cap_payload = {"objective": prompt["objective"], "constraints": prompt["constraints"],
                               "shared_memory": memory[:1]}
                cap = len(json.dumps(cap_payload, ensure_ascii=False).encode("utf-8"))
                long_payload = cap_payload | {"shared_memory": memory + [{"excerpt": "界" * 7000}]}
                self.assertGreater(len(json.dumps(long_payload, ensure_ascii=False).encode("utf-8")), cap)
                packed = pack_agent_context(long_payload, max_bytes=cap, optional_sequences=("shared_memory",))
                self.assertEqual(packed, cap_payload)
                self.assertTrue(packed["shared_memory"][0]["disputed"])
                self.assertEqual(len(long_payload["shared_memory"]), len(memory) + 1)
                with self.assertRaises(ValueError):
                    pack_agent_context(long_payload, max_bytes=16, optional_sequences=("shared_memory",))

                replay = checkpointed_objective_study(saver, key, **params, validate_project_evidence=lambda _: True)
                self.assertEqual(replay["shared_memory"], result["shared_memory"])
                self.assertEqual(len(requests), 3)

    def test_directional_conflicts_require_the_same_context(self):
        self.assertTrue(_opposes("Caching increases latency.", "Caching reduces latency."))
        self.assertFalse(_opposes("Caching increases latency.", "Caching reduces cost."))
        self.assertFalse(_opposes("Caching increases latency.", "Caching increases latency."))
        self.assertFalse(_opposes("Caching is useful.", "Caching is not always useful."))

    def test_qualified_claims_and_contractions(self):
        self.assertTrue(_opposes("Caching lowers latency.", "Caching doesn’t reduce latency."))
        self.assertTrue(_opposes("A is stable.", "A isn't stable."))
        for other in ("Caching doesn't reduce cost.", "Caching doesn't lower latency under load.",
                      "Caching may increase latency.", "Caching doesn't always lower latency."):
            self.assertFalse(_opposes("Caching lowers latency.", other))
        self.assertFalse(_opposes("Latency may increase.", "Latency may decrease."))
        self.assertFalse(_opposes("A does not raise costs.", "A does not reduce costs."))

    def measured_study(self, *, alternate=False, claims_disagree=False):
        def call(route, operation, request):
            result = self.call(route, operation, request)
            if route == "planner":
                return result
            item = result.approaches[0].model_dump()
            first = item["title"] == "First"
            item["hypothesis"] = ("Candidate development accuracy is higher than the baseline." if first
                                  else "Candidate development accuracy isn't higher than the baseline.")
            item["decision_rule"] = {"feature": "x", "minimum": 3 if alternate and not first else 2,
                                     "at_or_above": True}
            if claims_disagree:
                item["claims"][0]["claim"] = "Caching lowers latency." if first else "Caching doesn't lower latency."
            return SpecialistResult.model_validate({"approaches": [item], "open_questions": []})

        benchmark = {"baseline": {"feature": "x", "minimum": 3, "at_or_above": True},
                     "cases": [{"features": {"x": i}, "expected": i >= 2} for i in range(4)]}
        return self.params | {"call": call, "plan": self.params["plan"] | {"decision_benchmark": benchmark},
                              "share_findings": 2, "budget": ObjectiveModelBudget(max_iterations=0)}

    def test_development_measurement_resolves_only_the_pinned_predicate_on_replay(self):
        saver = InMemorySaver()
        args = self.measured_study()
        first = checkpointed_objective_study(saver, "measured", **args, validate_project_evidence=lambda _: True)
        memory = first["shared_memory"]
        self.assertEqual(memory["conflicts"], [])
        resolution, = memory["resolutions"]
        self.assertEqual(resolution["supported_entry_id"], memory["entries"][0]["id"])
        self.assertEqual(resolution["measurement_sha256"], fingerprint(first["citation_audit"][0]["experiment"]))
        replay = checkpointed_objective_study(saver, "measured", **args, validate_project_evidence=lambda _: True)
        self.assertEqual(memory, replay["shared_memory"])
        self.assertTrue(validate_resolutions(memory, first["citation_audit"]))
        self.assertFalse(validate_resolutions(memory | {"resolutions": []}, first["citation_audit"]))
        changed = [audit | {"experiment": {}} for audit in first["citation_audit"]]
        self.assertFalse(validate_resolutions(memory, changed))
        self.assertEqual(len(self.requests), 2)
        with self.assertRaises(ProjectEvidenceUnavailable):
            checkpointed_objective_study(saver, "measured", **args, validate_project_evidence=lambda _: False)

    def test_different_recipes_and_unrelated_claims_are_never_settled_by_accuracy(self):
        args = self.measured_study()
        result = conduct_objective_study(**(args | {"plan": self.params["plan"]}))
        self.assertFalse(result["shared_memory"]["resolutions"])
        self.assertEqual(result["research_status"], "partial")
        result = conduct_objective_study(**self.measured_study(alternate=True))
        self.assertFalse(result["shared_memory"]["resolutions"])
        self.assertEqual(result["research_status"], "partial")
        result = conduct_objective_study(**self.measured_study(claims_disagree=True))
        self.assertEqual(len(result["shared_memory"]["resolutions"]), 1)
        self.assertEqual(result["research_status"], "partial")
        self.assertEqual(result["shared_memory"]["conflicts"][0]["statements"],
                         ["Caching lowers latency.", "Caching doesn't lower latency."])

    def test_legacy_projection_keeps_pinned_disagreement_semantics(self):
        result = conduct_objective_study(**(self.measured_study() | {"share_findings": True}))
        self.assertNotIn("resolutions", result["shared_memory"])
        self.assertEqual(result["shared_memory"]["conflicts"], [])

    def test_resolution_rejects_mismatched_cohorts_and_invalid_counts(self):
        result = conduct_objective_study(**self.measured_study())
        left, right = result["shared_memory"]["entries"]
        receipt = result["citation_audit"][0]["experiment"]
        self.assertIsNone(_resolve_accuracy(left, right, {
            left["id"]: receipt, right["id"]: receipt | {"cohort_sha256": "f" * 64},
        }))
        for change in ({"status": "no_development_gain"}, {"candidate_correct": 5},
                       {"candidate_sha256": None}, {"baseline_correct": True}):
            with self.subTest(change=change):
                invalid = {entry["id"]: receipt | change for entry in (left, right)}
                self.assertIsNone(_resolve_accuracy(left, right, invalid))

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

    def test_v2_resumes_first_synced_checkpoint_only_with_exact_study_authority(self):
        class CrashAfterInput(InMemorySaver):
            interrupt = True

            def put(self, config, checkpoint, metadata, new_versions):
                saved = super().put(config, checkpoint, metadata, new_versions)
                if self.interrupt and metadata.get("source") == "input":
                    self.interrupt = False
                    raise RuntimeError("offline worker loss after synced objective input")
                return saved

        store = CrashAfterInput()
        thread_id = f"objective-v2-input:{self.params['plan_id']}"
        options = self.params | {"select_eligible_durable_followup": True, "gather": lambda *_: []}
        with self.assertRaisesRegex(RuntimeError, "loss after synced objective input"):
            checkpointed_objective_study(store, thread_id, **options)
        self.assertEqual(self.requests, [])
        with self.assertRaisesRegex(ValueError, "authority|inputs changed"):
            checkpointed_objective_study(store, thread_id, **(options | {
                "plan": {"objective": "Wrong objective for this checkpoint."}}))
        self.assertEqual(self.requests, [])
        receipt = checkpointed_objective_study(store, thread_id, **options)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(checkpointed_objective_study(store, thread_id, **options), receipt)
        self.assertEqual(len(self.requests), 3)

    def test_pinned_durable_followup_skips_unavailable_or_duplicate_parents_without_changing_legacy(self):
        from .test_durable_objective_grants import specialist

        budget = ObjectiveModelBudget.model_validate({"max_calls": 7, "max_tokens": 21000, "max_iterations": 1,
            "specialist_budget": {"max_calls": 4, "max_tokens": 10000, "max_active": 1, "durable_grants": True}})
        eligible = {"role": "Trace corroboration", "profile": "research",
                    "question": "Which independent source corroborates the finding?"}
        for order, bad_profile, available, new_policy in (
            (("Scope", "Duplicate", "Verification"), None, True, True),
            (("Duplicate", "Verification", "Scope"), "reasoning", True, True),
            (("Scope", "Duplicate", "Verification"), None, False, True),
            (("Scope", "Duplicate", "Verification"), None, True, False),
        ):
            with self.subTest(order=order, bad_profile=bad_profile, available=available, new_policy=new_policy):
                requests = []

                def call(route, operation, request):
                    if route == "planner":
                        return request.structured_contract.model_validate({"title": "Document controls",
                            "interpretation": "Analyze evidence gaps.", "questions": ["What is valid?"],
                            "success_criteria": ["Report limits."], "specialists": [specialist(role) for role in order]})
                    assignment = request.research_assignment
                    role = assignment["role"]
                    requests.append(assignment)
                    result = {"approaches": [{"title": role, "hypothesis": "Evidence is incomplete.", "claims": [],
                                              "proposed_test": "Check documents", "prototype": "No code."}],
                              "open_questions": ["What is missing?"]}
                    if role == "Verification" and available:
                        result["followup"] = eligible
                    if role == "Duplicate":
                        duplicate = specialist("Scope", profile=bad_profile or "research")
                        result["followup"] = {key: duplicate[key] for key in ("role", "question", "profile")}
                    return request.structured_contract.model_validate(result)

                options = self.params | {"budget": budget, "gather": lambda *_: [], "call": call,
                                         "share_findings": 2, "evidence_revision": True,
                                         "select_eligible_durable_followup": new_policy}
                checkpointer = InMemorySaver()
                key = f"objective-followup:{self.params['plan_id']}"
                receipt = checkpointed_objective_study(checkpointer, key, **options)
                expected = [*order, eligible["role"]] if available and new_policy else list(order)
                self.assertEqual([entry["role"] for entry in requests], expected)
                if available and new_policy:
                    self.assertEqual(requests[-1]["parent_id"], next(row["id"] for row in requests
                                                                    if row["role"] == "Verification"))
                    self.assertEqual(requests[-1]["iteration"], 1)
                else:
                    self.assertEqual(receipt["adaptive_decision"]["status"], "deferred_no_durable_parent_proposal")
                self.assertEqual(checkpointed_objective_study(checkpointer, key, **options), receipt)
                self.assertEqual(len(requests), len(expected))
                with self.assertRaisesRegex(ValueError, "authority does not match"):
                    checkpointed_objective_study(checkpointer, key, **(options | {
                        "select_eligible_durable_followup": not new_policy}))
                with self.assertRaisesRegex(ValueError, "authority does not match"):
                    checkpointed_objective_study(checkpointer, key, **(options | {"rank_distinct_passages": True}))
                self.assertEqual(len(requests), len(expected))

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
