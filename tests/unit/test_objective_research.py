import json
import tempfile
import unittest
from hashlib import sha256
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from research.intelligence.model_runtime import build_local_objective_runtime, load_model_runtime_config
from research.intelligence.gateway_errors import ObjectiveModelBudgetExceeded, OperationUncertainError, PolicyDeniedError, RejectedModelResponse
from research.intelligence.usage import UsageLedger
from research.kernel import Scope
from research.evaluation.decision_rules import DecisionBenchmark, evaluate_decision_rule
from research.experiments.workspace import ExperimentalWorkspace
from research.api.settings import local_objective_models_enabled
from research.knowledge.public_references import collect_public_references
from research.orchestration.objective_research import checkpointed_objective_study, conduct_objective_study, ObjectiveProposal, SpecialistResult, WorkspaceSpecialistResult, prioritize_hypotheses
from research.orchestration.objective_research import eligible_objective_specialists
from research.persistence.objective_model_calls import ObjectiveModelCalls


class ObjectiveResearchTests(unittest.TestCase):
    def test_hypothesis_ranking_counts_distinct_verified_passages_only_under_new_pin(self):
        from research.orchestration.objective_research import audit_approach

        first = "The cache revalidates a stale object before sending it."
        second = "The conditional response retains the existing payload."
        sources = [{"id": "one", "excerpt": first}, {"id": "two", "excerpt": second}]
        repeated = [{"claim": "Documents revalidation.", "evidence_id": "one", "quote": first}] * 4
        distinct = [repeated[0], {"claim": "Documents conditional response.", "evidence_id": "two", "quote": second}]
        runs = []
        for title, claims in (("Repeated citation", repeated), ("Distinct passages", distinct)):
            result = SpecialistResult.model_validate({"open_questions": [], "approaches": [{"title": title,
                "hypothesis": "Use conditional cache revalidation.", "proposed_test": "Check stale reads.", "claims": claims}]})
            runs.append((title, None, sources, result, [audit_approach(result.approaches[0], sources)]))
        old = prioritize_hypotheses(runs, ["Check stale reads."])
        new = prioritize_hypotheses(runs, ["Check stale reads."], rank_distinct_passages=True)
        self.assertEqual(old[0]["title"], "Repeated citation")
        self.assertNotIn("distinct_matched_passages", old[0])
        self.assertEqual(new[0]["title"], "Distinct passages")
        self.assertEqual(new[0]["distinct_matched_passages"], 2)
        self.assertEqual(new[0]["verification"], "unverified_hypothesis")
        self.assertEqual(len(runs[0][4][0]["claims"]), 4)

    def test_cache_policy_citation_rejects_conflicting_excerpts_with_the_same_identity(self):
        from research.orchestration.objective_research import ProposedApproach, audit_approach

        quote = "Pinned entries never expire while a reader holds the cache lock."
        left = {"id": "cache-notes", "excerpt": quote}
        right = {"id": "cache-notes", "excerpt": "Pinned entries can expire even while a reader holds the cache lock."}
        approach = ProposedApproach(title="Cache expiry", hypothesis="Pins prevent expiry.",
            proposed_test="Inspect the documented expiry rule.", claims=[{"claim": "Pins prevent expiry.",
                "evidence_id": "cache-notes", "quote": quote}])
        for sources in ([left, right], [right, left], [left, right, left]):
            audit = audit_approach(approach, sources)
            self.assertEqual((audit["matching_quotes"], audit["unverified_citations"]), (0, 1))
            self.assertFalse(audit["claims"][0]["quote_matched"])
        self.assertEqual(audit_approach(approach, [left, left])["matching_quotes"], 1)

    def test_checkpoint_without_shared_memory_requires_exact_plan_authority(self):
        from langgraph.checkpoint.memory import InMemorySaver

        saver, plan_id = InMemorySaver(), uuid4()
        params = dict(plan_id=plan_id, plan={"objective": "Review the proof"},
                      plan_sha256="a" * 64, share_findings=0, alive=lambda: True)
        with patch("research.orchestration.objective_research.conduct_objective_study",
                   return_value={"research_status": "reviewed"}) as conduct:
            first = checkpointed_objective_study(saver, "test-key", **params)
            self.assertEqual(first, checkpointed_objective_study(saver, "test-key", **params))
            for changed in ({"plan_id": uuid4()}, {"plan_sha256": "b" * 64}):
                with self.assertRaisesRegex(ValueError, "checkpoint or plan"):
                    checkpointed_objective_study(saver, "test-key", **(params | changed))
            conduct.assert_called_once()

    def test_legacy_terminal_checkpoint_uses_scoped_plan_key_without_rewriting_receipt(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.graph import END, START, StateGraph
        from research.orchestration.objective_research import ObjectiveGraphState

        saver, plan_id = InMemorySaver(), uuid4()
        thread = f"research-v1:objective:{uuid4()}:{uuid4()}:{plan_id}"
        receipt = {"research_status": "reviewed"}
        graph = StateGraph(ObjectiveGraphState)
        graph.add_node("investigate", lambda _: {"receipt": receipt})
        graph.add_edge(START, "investigate").add_edge("investigate", END)
        graph.compile(checkpointer=saver).invoke(
            {"public_sources": []}, {"configurable": {"thread_id": thread}})
        params = dict(plan={"objective": "Review the proof"}, plan_sha256="a" * 64, alive=lambda: True)
        with patch("research.orchestration.objective_research.conduct_objective_study") as conduct:
            self.assertEqual(checkpointed_objective_study(saver, thread, plan_id=plan_id, **params), receipt)
            with self.assertRaisesRegex(ValueError, "checkpoint or plan"):
                checkpointed_objective_study(saver, thread, plan_id=uuid4(), **params)
            conduct.assert_not_called()

    def test_specialist_identity_ignores_model_whitespace_without_rewriting_assignment(self):
        primary = SimpleNamespace(role="Evidence reviewer", question="Does the proof terminate?", profile="research")
        duplicate = SimpleNamespace(role="EVIDENCE  reviewer", question="Does the proof\nterminate?", profile="research")
        distinct = SimpleNamespace(role=primary.role, question="Does the proof cover the empty graph?", profile="research")
        denied = SimpleNamespace(role="Other reviewer", question=primary.question, profile="not-approved")
        specs, seen = eligible_objective_specialists(
            SimpleNamespace(specialists=[primary, duplicate, distinct, denied]),
            SimpleNamespace(model_profiles={"research"}),
        )
        self.assertEqual(specs, [primary, distinct])
        self.assertEqual(len(seen), 2)

    def test_checkpointed_objective_reuses_reference_snapshot_and_terminal_receipt(self):
        from langgraph.checkpoint.memory import InMemorySaver

        checkpointer = InMemorySaver()
        thread = str(uuid4())
        source = {"id": "immutable-article", "excerpt": "Pinned evidence"}
        collect = Mock(return_value=([source], []))
        observed = []

        def investigate(**kwargs):
            observed.append(kwargs["collect_public"]())
            if len(observed) == 1:
                raise RuntimeError("interrupted investigation")
            return {"collected_public_sources": [source], "research_status": "reviewed"}

        with patch("research.orchestration.objective_research.conduct_objective_study", side_effect=investigate):
            with self.assertRaisesRegex(RuntimeError, "interrupted investigation"):
                checkpointed_objective_study(checkpointer, thread, collect_public=collect, alive=lambda: True)
            receipt = checkpointed_objective_study(checkpointer, thread, collect_public=collect, alive=lambda: True)
            self.assertEqual(receipt, checkpointed_objective_study(checkpointer, thread, collect_public=collect, alive=lambda: True))

        self.assertEqual(receipt["collected_public_sources"], [source])
        self.assertEqual(observed, [([source], []), ([source], [])])
        collect.assert_called_once()

    def test_scoped_evidence_is_checkpointed_before_specialist_and_revalidated_on_resume(self):
        from langgraph.checkpoint.memory import InMemorySaver

        saver = InMemorySaver()
        source = {"id": "chunk-one", "version_id": str(uuid4()), "excerpt": "Pinned content"}
        gather = Mock(return_value=[source])
        validate = Mock(return_value=True)
        seen = []

        def investigate(**kwargs):
            seen.append(kwargs["gather"]("0", "What evidence is in the source?"))
            if len(seen) == 1:
                raise RuntimeError("worker interrupted after resolving evidence")
            return {"evidence": seen[-1]}

        with patch("research.orchestration.objective_research.conduct_objective_study", side_effect=investigate):
            kwargs = {"gather": gather, "validate_project_evidence": validate, "alive": lambda: True}
            with self.assertRaisesRegex(RuntimeError, "worker interrupted"):
                checkpointed_objective_study(saver, "scoped-test", **kwargs)
            validate.return_value = False
            with self.assertRaisesRegex(PermissionError, "no longer available"):
                checkpointed_objective_study(saver, "scoped-test", **kwargs)
            validate.return_value = True
            result = checkpointed_objective_study(saver, "scoped-test", **kwargs)
        self.assertEqual(result, {"evidence": [source]})
        self.assertEqual(seen, [[source], [source]])
        gather.assert_called_once_with("0", "What evidence is in the source?")
        self.assertEqual(validate.call_count, 3)

    def test_corrupted_bounded_checkpoint_excerpt_stops_before_specialist(self):
        from langgraph.checkpoint.memory import InMemorySaver

        class CorruptibleSaver(InMemorySaver):
            corruption = None

            def get_tuple(self, config):
                saved = super().get_tuple(config)
                if saved and self.corruption and ":evidence:" in config["configurable"]["thread_id"]:
                    channels = saved.checkpoint["channel_values"]
                    if channels.get("excerpts"):
                        channels["excerpts"] = [self.corruption(channels["excerpts"][0])]
                return saved

        saver = CorruptibleSaver()
        excerpt = "Exact bounded passage — kept verbatim."
        source = {"id": "chunk", "version_id": str(uuid4()), "excerpt": excerpt,
                  "excerpt_sha256": sha256(excerpt.encode("utf-8")).hexdigest()}
        gather = Mock(return_value=[source])
        specialist = Mock(side_effect=[RuntimeError("worker interrupted"), {"status": "complete"}])

        def investigate(**kwargs):
            return specialist(kwargs["gather"]("0", "What is pinned?"))

        kwargs = dict(gather=gather, validate_project_evidence=lambda _: True, alive=lambda: True)
        with patch("research.orchestration.objective_research.conduct_objective_study", side_effect=investigate):
            with self.assertRaisesRegex(RuntimeError, "worker interrupted"):
                checkpointed_objective_study(saver, "scoped-digest", **kwargs)
            for corrupt in (lambda row: row | {"excerpt": "Altered text"},
                            lambda row: row | {"excerpt": "\ud800"}, lambda _: "malformed row"):
                saver.corruption = corrupt
                with self.assertRaisesRegex(PermissionError, "pinned project source"):
                    checkpointed_objective_study(saver, "scoped-digest", **kwargs)
            specialist.assert_called_once_with([source])
            saver.corruption = None
            self.assertEqual(checkpointed_objective_study(saver, "scoped-digest", **kwargs), {"status": "complete"})
            self.assertEqual(checkpointed_objective_study(saver, "scoped-digest", **kwargs), {"status": "complete"})
        gather.assert_called_once_with("0", "What is pinned?")
        self.assertEqual(specialist.call_count, 2)

    def test_source_only_specialist_does_not_gather_or_receive_project_evidence(self):
        from research.orchestration.objective_research import InvestigationProposal
        pinned = {"id": "pinned", "url": "https://manual.example/current", "excerpt": "Exact passage"}
        plan = {"objective": "Using only https://manual.example/current, explain behavior.",
                "domain": "exploratory_research", "source_version_ids": [str(uuid4())],
                "prior_evidence": {"findings": ["Old project evidence"]}}
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                  specialist_route_by_logical_model={"research": "specialist"})
        ask = Mock(side_effect=[
            InvestigationProposal.model_validate({
                "title": "Review", "interpretation": "Explain behavior.", "methodology": "Read the manual.",
                "needs": [], "questions": ["What is documented?"], "success_criteria": ["Explain behavior."],
                "specialists": [{"role": "Reader", "question": "Review the manual.", "profile": "research"}],
            }),
            SpecialistResult.model_validate({"open_questions": [], "approaches": [{
                "title": "Interpretation", "hypothesis": "Explain the behavior.",
                "proposed_test": "Check against the manual.", "claims": [],
            }]}),
        ])
        gather = Mock(return_value=[{"id": "internal", "excerpt": "Old project evidence"}])
        conduct_objective_study(plan_id=uuid4(), plan=plan, runtime=runtime, call=ask, gather=gather,
                                alive=lambda: True, collect_public=Mock(return_value=([pinned], [])),
                                budget=SimpleNamespace(max_calls=2, max_iterations=0))
        gather.assert_not_called()
        planner, specialist = [json.loads(entry.args[2].structured_input) for entry in ask.call_args_list]
        self.assertIsNone(planner["prior_outcome"])
        self.assertIn("Exact passage", json.dumps(specialist["evidence"]))
        self.assertNotIn("Old project evidence", json.dumps(specialist))

    def test_saved_understanding_drives_planner_and_specialist_inputs(self):
        objective = "Compare persistent agent memory architectures without writing code."
        criteria = ["Retain important memory across restarts.", "Explain how to measure communication latency."]
        review = {"interpretation": {
            "intent": "Compare architectures for shared, persistent agent memory.",
            "problem": "Agents need to retain and share important information.",
            "expected_outcomes": ["Explain cost and latency trade-offs."],
            "deliverables": ["An architecture comparison."],
            "declared_constraints": ["Stay within the existing database."],
            "explicit_constraint_quotes": ["without writing code"],
            "inferred_constraints": [], "assumptions": [], "unspecified_information": [],
            "success_criteria": criteria, "clarifying_questions": [],
        }, "clarification_answers": [{"question": "Which agents share state?", "answer": "Agents in one workspace only."}]}
        plan = {"objective": objective, "constraints": ["Stay within the existing database."],
                "objective_understanding": review, "domain": "exploratory_research",
                "evaluation_criteria": ["Legacy generic criterion"]}

        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                  specialist_route_by_logical_model={"research": "specialist"})
        from research.orchestration.objective_research import InvestigationProposal
        proposal = InvestigationProposal.model_validate({
            "title": "Memory designs", "interpretation": "Compare memory designs.",
            "methodology": "Compare recovery guarantees and communication costs.",
            "needs": [{"resource": "Design documentation", "purpose": "Check durability claims", "required": True}],
            "questions": ["How do the alternatives compare?"],
            "success_criteria": ["Planner suggested a different criterion."],
            "specialists": [{"role": "Architecture reviewer", "question": "Compare memory designs.", "profile": "research"}],
        })
        finding = SpecialistResult.model_validate({"open_questions": [], "approaches": [{
            "title": "Shared store", "hypothesis": "Retain important memory across restarts.",
            "proposed_test": "Measure communication latency.", "claims": [],
        }]})

        for requested in ("auto", "architecture_comparison"):
            with self.subTest(requested=requested):
                captured = []

                def call(route, operation, request):
                    captured.append((route, operation, json.loads(request.structured_input)))
                    return proposal if route == "planner" else finding

                result = conduct_objective_study(plan_id=uuid4(), plan=plan | {"requested_domain": requested},
                    runtime=runtime, call=call, gather=lambda *_: [], alive=lambda: True,
                    budget=SimpleNamespace(max_calls=2, max_iterations=0))
                self.assertEqual([route for route, _, _ in captured], ["planner", "specialist"])
                self.assertEqual(captured[1][2]["methodology"], proposal.methodology)
                self.assertEqual(captured[1][2]["needs"], result["proposal"]["needs"])
                self.assertFalse(result["collected_public_sources"])
                self.assertEqual(result["limitations"], [
                    "No quotations were verified. Treat the proposed approaches as hypotheses."])
                self.assertFalse(any("experimental result" in gap for gap in result["resource_gaps"]))
                for _, _, body in captured:
                    self.assertEqual(body["objective"], objective)
                    self.assertEqual(body["objective_understanding"], review)
                    self.assertEqual(body["constraints"], plan["constraints"])
                    self.assertNotIn("workspace_request", body)
                    self.assertNotIn("evaluation_criteria", body)
                    if requested == "auto":
                        self.assertNotIn("requested_method", body)
                    else:
                        self.assertEqual(body["requested_method"], requested)
                self.assertIn("Plan the research using the saved objective understanding", captured[0][2]["task"])
                self.assertEqual(captured[1][2]["criteria"], criteria)
                self.assertGreater(result["hypotheses"][0]["criterion_overlap"], 0)

        from research.orchestration.objective_research import InvestigationMethod, ObjectiveSynthesis
        for needs in ([], [need.model_dump() for need in proposal.needs]):
            review["interpretation"]["needs"] = needs
            prompts = []

            def reuse(route, operation, request):
                prompts.append(json.loads(request.structured_input))
                if operation == "synthesis":
                    self.assertEqual(route, "planner")
                    self.assertIs(request.structured_contract, ObjectiveSynthesis)
                    return {"answer": "Choose the shared store for this workspace.",
                            "reasoning": ["Existing database access satisfies the stated constraint."],
                            "limitations": ["Operational latency is unmeasured."],
                            "criterion_verdicts": [{"criterion_index": i, "verdict": "met", "reason": "Covered."}
                                                   for i in reversed(range(len(criteria)))]}
                if route == "planner":
                    self.assertIs(request.structured_contract, InvestigationMethod)
                    return InvestigationMethod.model_validate(proposal.model_dump(exclude={"needs"}))
                return finding

            gather = Mock(return_value=[])
            collect_public = Mock(return_value=([], []))
            receipt = conduct_objective_study(plan_id=uuid4(), plan=plan, runtime=runtime, call=reuse,
                                    gather=gather, collect_public=collect_public, alive=lambda: True,
                                    budget=SimpleNamespace(max_calls=4, max_iterations=0 if needs else 1))
            if needs:
                self.assertEqual(receipt["resource_matches"][0]["status"], "no_match")
                self.assertEqual(receipt["research_status"], "partial")
                gather.assert_called()
                collect_public.assert_called_once()
            else:
                gather.assert_not_called()
                collect_public.assert_not_called()
                self.assertIn("Answer the assigned question", prompts[1]["task"])
                self.assertEqual(receipt["iteration_history"], [])
                self.assertEqual(receipt["limitations"], [])
                synthesis = receipt["synthesis"]
                self.assertEqual(synthesis["answer"], "Choose the shared store for this workspace.")
                self.assertEqual(synthesis["assessment"], "model_self_check")
                self.assertEqual([row["criterion"] for row in synthesis["criterion_verdicts"]], criteria)
            self.assertEqual(len(prompts), 3)
            self.assertEqual(receipt["synthesis"]["assessment"], "model_self_check")
            if needs:
                self.assertTrue(prompts[-1]["open_gaps"])
            for prompt in prompts:
                self.assertEqual(prompt["objective_understanding"]["interpretation"]["needs"], needs)
                self.assertNotIn("needs", prompt)

        review["interpretation"]["needs"] = []
        prompts.clear()
        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=reuse, gather=Mock(), alive=lambda: True,
            budget=SimpleNamespace(max_calls=2, max_iterations=1))
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("synthesis", receipt)
        self.assertEqual(receipt["research_status"], "partial")
        self.assertIn({"stage": "synthesis", "reason": "model_budget_reached"}, receipt["model_limits"])
        self.assertTrue(receipt["hypotheses"])

        def three_call_study(route, operation, request):
            result = reuse(route, operation, request)
            if operation == "plan":
                result = result.model_copy(update={"specialists": [*result.specialists,
                    result.specialists[0].model_copy(update={"role": "Second architecture reviewer"})]})
            return result

        prompts.clear()
        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=three_call_study, gather=Mock(), alive=lambda: True,
            budget=SimpleNamespace(max_calls=3, max_iterations=1))
        self.assertEqual(len(prompts), 3)
        self.assertIn("synthesis", receipt)
        self.assertEqual(len(receipt["specialists"]), 1)
        self.assertTrue(any("Second architecture reviewer" in gap for gap in receipt["resource_gaps"]))

        def mismatched_criteria(route, operation, request):
            result = reuse(route, operation, request)
            if operation == "synthesis":
                result["criterion_verdicts"][0]["criterion_index"] = len(criteria)
            return result

        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=mismatched_criteria, gather=Mock(), alive=lambda: True,
            budget=SimpleNamespace(max_calls=3, max_iterations=0))
        self.assertNotIn("synthesis", receipt)
        self.assertIn({"stage": "synthesis", "reason": "synthesis_criterion_mismatch"}, receipt["model_limits"])
        self.assertTrue(receipt["hypotheses"])

        for reason, max_calls, should_retry, retry_stop in (
            ("output_truncated", 4, True, None),
            ("output_truncated", 3, False, None),
            ("invalid_structure", 4, False, None),
            ("provider_outcome_uncertain", 5, False, None),
            ("output_truncated", 5, True, "output_truncated"),
            ("output_truncated", 5, True, "provider_outcome_uncertain"),
        ):
            with self.subTest(reason=reason, max_calls=max_calls, retry_stop=retry_stop):
                synthesis_attempts = []

                def interrupted_synthesis(route, operation, request):
                    if operation not in ("synthesis", "synthesis:concise"):
                        return reuse(route, operation, request)
                    body = json.loads(request.structured_input)
                    synthesis_attempts.append((operation, body, request.output_allowance))
                    if operation == "synthesis":
                        if reason == "provider_outcome_uncertain":
                            raise OperationUncertainError("The first synthesis has no settled result.")
                        raise RejectedModelResponse(reason)
                    if retry_stop == "provider_outcome_uncertain":
                        raise OperationUncertainError("The concise operation has no settled result.")
                    if retry_stop:
                        raise RejectedModelResponse(retry_stop)
                    return reuse(route, "synthesis", request)

                completed = conduct_objective_study(
                    plan_id=uuid4(), plan=plan, runtime=runtime, call=interrupted_synthesis,
                    gather=Mock(), alive=lambda: True,
                    budget=SimpleNamespace(max_calls=max_calls, max_iterations=0))
                self.assertEqual([item[0] for item in synthesis_attempts],
                                 ["synthesis", "synthesis:concise"] if should_retry else ["synthesis"])
                if should_retry:
                    _, first, cap = synthesis_attempts[0]
                    _, concise, retry_cap = synthesis_attempts[1]
                    self.assertLessEqual(retry_cap, cap)
                    self.assertEqual({k: v for k, v in concise.items() if k != "response_instruction"}, first)
                    self.assertIn("every supplied criterion index", concise["response_instruction"])
                    self.assertNotIn("Assign just one specialist", concise["task"])
                    if retry_stop:
                        self.assertNotIn("synthesis", completed)
                        self.assertIn({"stage": "synthesis", "reason": retry_stop}, completed["model_limits"])
                        self.assertIn({"operation_id": "synthesis", "reason": "output_truncated", "status": "attempted"},
                                      completed["response_retries"])
                        self.assertEqual(completed["research_status"], "partial")
                        self.assertTrue(completed["hypotheses"])
                        self.assertTrue(completed["citation_audit"])
                    else:
                        self.assertIn("synthesis", completed)
                else:
                    self.assertNotIn("synthesis", completed)
                    self.assertIn({"stage": "synthesis", "reason": reason}, completed["model_limits"])
                    if reason == "provider_outcome_uncertain":
                        self.assertEqual(completed["research_status"], "partial")
                        self.assertTrue(completed["hypotheses"] and completed["citation_audit"])
                        self.assertFalse(any(row["operation_id"] == "synthesis" for row in completed["response_retries"]))

        # Each specialist request fits individually, but combined evidence
        # would exceed the gateway's hard structured-request limit.
        review["interpretation"]["needs"] = [need.model_dump() for need in proposal.needs]
        prompts.clear()

        def per_specialist_sources(index, _question):
            return [{"id": f"{index}-{i}", "name": "Synthetic fixture", "excerpt": "x" * 5200}
                    for i in range(2)] if index in {"0", "1"} else []

        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=three_call_study,
            gather=per_specialist_sources, alive=lambda: True,
            budget=SimpleNamespace(max_calls=4, max_iterations=0))
        self.assertEqual(sum(len(row["evidence"]) for row in receipt["specialists"]), 4)
        self.assertEqual(prompts[-1]["objective"], objective)
        self.assertEqual(prompts[-1]["constraints"], plan["constraints"])
        self.assertEqual([row["criterion"] for row in prompts[-1]["criteria"]], criteria)
        self.assertGreater(len(prompts[-1]["evidence"]), 0)
        self.assertLess(len(prompts[-1]["evidence"]), 4)
        self.assertIn("synthesis", receipt)

        from research.agents.resource_allocation import pack_agent_context

        near_limit_attempts = []

        def near_limit_pack(payload, **options):
            packed = pack_agent_context(payload, **options)
            if "citation_audit" in payload and "response_instruction" not in payload:
                # Keep real gathered optional evidence; put the first request just below
                # the gateway limit without inflating either specialist prompt.
                padding = 17_950 - len(json.dumps(packed, ensure_ascii=False))
                packed["task"] += "x" * padding
            return packed

        def near_limit_synthesis(route, operation, request):
            if operation in ("synthesis", "synthesis:concise"):
                near_limit_attempts.append(request.structured_input)
                if operation == "synthesis":
                    raise RejectedModelResponse("output_truncated")
                return reuse(route, "synthesis", request)
            return reuse(route, operation, request)

        with patch("research.orchestration.objective_research.pack_agent_context", side_effect=near_limit_pack):
            receipt = conduct_objective_study(
                plan_id=uuid4(), plan=plan, runtime=runtime, call=near_limit_synthesis,
                gather=per_specialist_sources, alive=lambda: True,
                budget=SimpleNamespace(max_calls=5, max_iterations=0))
        initial, retry = near_limit_attempts
        self.assertGreater(len(initial), 17_800)
        self.assertLessEqual(len(retry), 18_000)
        retry_body = json.loads(retry)
        old_retry = json.loads(initial) | {"response_instruction": retry_body["response_instruction"]}
        self.assertGreater(len(json.dumps(old_retry, ensure_ascii=False)), 18_000)
        for field in ("objective", "constraints", "criteria"):
            self.assertEqual(retry_body[field], json.loads(initial)[field])
        self.assertIn("synthesis", receipt)
        review["interpretation"]["needs"] = []

        runtime.local_development = True
        runtime.config = SimpleNamespace(routes=[
            SimpleNamespace(route_id="planner", charge_class="metered", model="example/model", feature="plan"),
        ])
        for opt_out, charge_class, local, expected in (
            (True, "metered", True, 2400),
            (False, "metered", True, 1200),
            (True, "verified_zero", True, 1200),
            (True, "metered", False, 1200),
        ):
            runtime.local_development = local
            runtime.config.routes[0].charge_class = charge_class
            synthesis_caps = []

            def capture_cap(route, operation, request):
                if operation == "synthesis":
                    synthesis_caps.append(request.output_allowance)
                return reuse(route, operation, request)

            sized = conduct_objective_study(
                plan_id=uuid4(), plan=plan, runtime=runtime, call=capture_cap, gather=Mock(),
                alive=lambda: True,
                budget=SimpleNamespace(max_calls=3, max_iterations=0, disable_aggregate_token_cap=opt_out),
            )
            self.assertEqual(synthesis_caps, [expected])
            self.assertIn("synthesis", sized)

        from research.intelligence.gateway_errors import ObjectiveModelBudgetExceeded

        def denied_synthesis(route, operation, request):
            if operation == "synthesis":
                raise ObjectiveModelBudgetExceeded("The durable ledger declined the final call.")
            return reuse(route, operation, request)

        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=denied_synthesis, gather=Mock(), alive=lambda: True,
            budget=SimpleNamespace(max_calls=3, max_iterations=0))
        self.assertNotIn("synthesis", receipt)
        self.assertEqual(receipt["research_status"], "partial")
        self.assertIn({"stage": "synthesis", "reason": "model_budget_reached"}, receipt["model_limits"])
        self.assertTrue(receipt["hypotheses"])

        review["interpretation"]["needs"] = [need.model_dump() for need in proposal.needs]

        excerpt = "Design notes about durability."
        source = {"id": "chunk", "name": "Design", "version_id": "version", "excerpt": excerpt,
                  "excerpt_sha256": sha256(excerpt.encode()).hexdigest()}
        prompts.clear()
        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=reuse,
            gather=lambda key, _: [source] if key == "need-0" else [], alive=lambda: True,
            budget=SimpleNamespace(max_calls=2, max_iterations=0))
        self.assertEqual(prompts[1]["evidence"], [source])
        self.assertEqual(receipt["resource_matches"][0]["source_ids"], ["chunk"])

        prompts.clear()
        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan, runtime=runtime, call=reuse,
            gather=lambda key, _: [source] if key == "need-0" else [], alive=lambda: True,
            budget=SimpleNamespace(max_calls=3, max_iterations=0))
        self.assertEqual(receipt["synthesis"]["assessment"], "model_self_check")
        self.assertEqual(prompts[-1]["evidence"], [source])
        self.assertEqual(prompts[-1]["citation_audit"], receipt["citation_audit"])

        review["interpretation"]["needs"] = []
        url = "https://example.org/design"
        public_source = {**source, "id": "public", "url": url, "retrieved_at": "2026-12-01T00:00:00Z"}
        public_source.pop("version_id")
        collect_public = Mock(return_value=([public_source], []))
        gather = Mock(return_value=[])
        prompts.clear()
        receipt = conduct_objective_study(
            plan_id=uuid4(), plan=plan | {"external_references": [url]}, runtime=runtime, call=reuse,
            gather=gather, collect_public=collect_public, alive=lambda: True,
            budget=SimpleNamespace(max_calls=2, max_iterations=0))
        gather.assert_not_called()
        collect_public.assert_called_once()
        self.assertEqual(prompts[1]["evidence"], [{k: v for k, v in public_source.items() if k != "retrieved_at"}])
        self.assertEqual(receipt["collected_public_sources"], [public_source])
        self.assertEqual(receipt["public_lookup"], "attempted")

    def test_reviewed_investigation_follows_material_questions_not_missing_quotes(self):
        from research.orchestration.objective_research import InvestigationMethod

        for needs, unresolved, expected_specialists in (
            ([], False, 1),
            ([], True, 2),
            ([{"kind": "literature", "resource": "Published proof", "purpose": "Check proof",
               "required": True}], False, 1),
        ):
            with self.subTest(needs=needs, unresolved=unresolved):
                plan = {"objective": "Explain the proof of a theorem without experiments.",
                        "objective_understanding": {"interpretation": {
                            "intent": "Explain a theorem", "problem": "Deductive reasoning",
                            "expected_outcomes": ["Understand the proof"], "deliverables": ["Proof"],
                            "declared_constraints": [], "explicit_constraint_quotes": [],
                            "inferred_constraints": [], "assumptions": [], "unspecified_information": [],
                            "success_criteria": ["Prove the result"], "clarifying_questions": [], "needs": needs}}}
                calls = []
                def call(route, operation, request):
                    payload = json.loads(request.structured_input)
                    calls.append((operation, payload))
                    if operation == "plan":
                        return InvestigationMethod.model_validate({
                            "title": "Proof", "interpretation": "Deduce the result",
                            "methodology": "Logical derivation", "questions": ["Why does it hold?"],
                            "success_criteria": ["Prove the result"],
                            "specialists": [{"role": "Proof reviewer", "question": "Derive it", "profile": "research"}]})
                    if operation == "synthesis":
                        return {"answer": "The proof requires the stated premises.",
                                "reasoning": ["Check each deductive step."], "limitations": [],
                                "criterion_verdicts": [{"criterion_index": 0, "verdict": "uncertain",
                                                       "reason": "The derivation needs review."}]}
                    first = len(calls) == 2
                    finding = {"approaches": [{"title": "Derivation", "hypothesis": "The result follows from induction.",
                                              "proposed_test": "Check the inductive step.", "claims": []}],
                               "open_questions": ["Is the induction step valid?"] if unresolved and first else []}
                    if unresolved and first:
                        finding["followup"] = {"role": "Logic reviewer", "question": "Check the induction step.",
                                               "profile": "research"}
                    return SpecialistResult.model_validate(finding)
                receipt = conduct_objective_study(plan_id=uuid4(), plan=plan, call=call,
                    runtime=SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                            specialist_route_by_logical_model={"research": "specialist"}),
                    gather=lambda *_: [], alive=lambda: True,
                    budget=SimpleNamespace(max_calls=5, max_iterations=2))
                self.assertEqual(len(receipt["specialists"]), expected_specialists)
                self.assertEqual(len(calls), expected_specialists + 2)
                self.assertEqual(receipt["synthesis"]["assessment"], "model_self_check")
                if needs:
                    self.assertEqual(receipt["research_status"], "partial")
                    self.assertTrue(receipt["resource_gaps"])
                if unresolved:
                    self.assertIn("material outstanding", receipt["iteration_history"][0]["reason"])

    def test_methodology_distinguishes_claim_evidence_from_required_measurements(self):
        note = "The daylighting comparison discusses classroom glare measurements but includes no measured observations."
        source = {"id": "fixture-publication", "name": "Daylighting comparison publication", "version_id": str(uuid4()),
                  "excerpt": note, "excerpt_sha256": sha256(note.encode()).hexdigest()}
        publication = {"resource": "Daylighting comparison publication", "purpose": "Check the glare discussion.",
                       "kind": "project_knowledge", "required": True}
        measurement = publication | {"resource": "Classroom glare measurements", "kind": "evaluation_data",
                                     "purpose": "Independently measure classroom glare."}
        cases = (
            ("Prove that the mean of an arithmetic sequence equals its midpoint.", "Pair terms algebraically.", [], "reviewed"),
            ("Compare the supplied publication's reasoning about classroom glare.", "Compare documented claims.",
             [publication], "reviewed"),
            ("Measure which daylighting design has less classroom glare.", "Require independently measured outcomes.",
             [publication, measurement], "partial"),
        )
        for objective, method, needs, status in cases:
            with self.subTest(method=method):
                constraint = "Use only supplied materials; do not write code or acquire new inputs."
                criterion = "Answer only to the degree the available evidence supports."
                plan = {"objective": objective, "constraints": [constraint], "objective_understanding": {"interpretation": {
                    "intent": objective, "problem": objective, "expected_outcomes": ["An evidence-limited answer."],
                    "deliverables": ["Short research brief."], "declared_constraints": [constraint],
                    "explicit_constraint_quotes": [], "inferred_constraints": [], "assumptions": [],
                    "unspecified_information": [], "success_criteria": [criterion], "clarifying_questions": [], "needs": needs}}}
                calls = []
                gather = Mock(return_value=[source])
                public = Mock(side_effect=AssertionError("No public acquisition permitted by the objective."))

                def call(route, operation, request):
                    payload = json.loads(request.structured_input)
                    calls.append((operation, payload))
                    if operation == "plan":
                        return request.structured_contract.model_validate({"title": "Scoped research", "interpretation": objective,
                            "methodology": method, "questions": [objective], "success_criteria": [criterion],
                            "specialists": [{"role": "Method reviewer", "question": objective, "profile": "research"}]})
                    if operation == "synthesis":
                        return request.structured_contract.model_validate({"answer": "Report only the supported conclusion.",
                            "reasoning": [method], "limitations": [], "criterion_verdicts": [{"criterion_index": 0,
                            "verdict": "met", "reason": "The brief addresses the question."}]})
                    claims = [{"evidence_id": source["id"], "quote": note, "claim": "The publication contains discussion only."}]
                    return request.structured_contract.model_validate({"open_questions": [], "approaches": [{"title": "Review scope",
                        "hypothesis": "Use only the evidence available.", "proposed_test": method, "claims": claims if needs else []}]})

                result = conduct_objective_study(plan_id=uuid4(), plan=plan, call=call, gather=gather,
                    collect_public=public, alive=lambda: True,
                    budget=SimpleNamespace(max_calls=3, max_iterations=0), share_findings=2, evidence_revision=True,
                    runtime=SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                            specialist_route_by_logical_model={"research": "specialist"}))
                self.assertEqual(len(calls), 3)
                self.assertEqual(calls[1][1]["methodology"], method)
                self.assertEqual(calls[-1][1]["constraints"], [constraint])
                self.assertEqual(result["research_status"], status)
                self.assertEqual(result["execution_status"], "unverified")
                self.assertEqual(result["synthesis"]["assessment"], "model_self_check")
                self.assertFalse(result["experimental_workspaces"])
                public.assert_not_called()
                if needs:
                    self.assertEqual(result["resource_matches"][0]["source_ids"], [source["id"]])
                    self.assertTrue(result["citation_audit"][0]["claims"][0]["quote_matched"])
                else:
                    gather.assert_not_called()
                    self.assertFalse(result["resource_matches"])
                if len(needs) > 1:
                    self.assertEqual(result["resource_matches"][1]["status"], "no_match")
                    self.assertFalse(result["resource_matches"][1]["source_ids"])
                    self.assertTrue(any("Verify Classroom glare measurements separately" in gap
                                        for gap in result["resource_gaps"]))

    def test_shorter_retry_can_recover_or_skip_without_losing_another_specialist(self):
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "research"},
                                  specialist_route_by_logical_model={"research": "specialist"})
        proposal = ObjectiveProposal.model_validate({
            "title": "Compare plans", "interpretation": "Compare the tradeoffs.", "questions": ["Which fits?"],
            "success_criteria": ["Measure the cost"], "specialists": [
                {"role": "Reviewer", "question": "Compare the first option", "profile": "research"},
                {"role": "Analyst", "question": "Compare the second option", "profile": "research"},
            ],
        })
        finding = SpecialistResult.model_validate({"open_questions": [], "approaches": [
            {"title": "A", "hypothesis": "Lower fixed cost", "proposed_test": "Measure cost", "claims": []},
        ]})
        for retry_succeeds in (True, False):
            with self.subTest(retry_succeeds=retry_succeeds):
                calls = []

                def call(route, operation, request):
                    payload = json.loads(request.structured_input)
                    if route == "planner":
                        self.assertNotIn("objective_understanding", payload)
                        return proposal
                    self.assertEqual(payload["criteria"], proposal.success_criteria)
                    if operation.endswith(":concise") is False:
                        self.assertEqual(list(payload)[:6], ["task", "objective", "specialist", "criteria",
                                                            "constraints", "experiment"])
                    if payload["specialist"]["role"] == "Reviewer":
                        calls.append(operation)
                        if not operation.endswith(":concise"):
                            raise RejectedModelResponse("output_truncated")
                        self.assertIn("shortest valid JSON", payload["response_instruction"])
                        if not retry_succeeds:
                            raise RejectedModelResponse("invalid_json")
                    return finding

                result = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Compare cost"}, runtime=runtime,
                    call=call, gather=lambda *_: [], alive=lambda: True, budget=SimpleNamespace(max_calls=None, max_iterations=0))
                self.assertEqual(calls, [calls[0], calls[0] + ":concise"])
                self.assertEqual(len(result["specialists"]), 2 if retry_succeeds else 1)
                self.assertEqual(result["research_status"], "reviewed" if retry_succeeds else "partial")
                if not retry_succeeds:
                    self.assertEqual(result["specialist_failures"][0]["status"], "skipped")
                    self.assertEqual(result["model_limits"][0]["reason"], "invalid_json")

    def test_workspace_json_recovery_keeps_exact_schema_and_does_not_repair_source(self):
        from research.intelligence.litellm_adapter import LiteLLMResearchModels, LiteLLMRequestError
        from research.orchestration.objective_research import (
            WorkspaceSpecialistResult, _reviewed_workspace_json_instruction, _reviewed_workspace_retry_instruction,
        )

        source = 'label = "a\\\\b"\nprint(label)\n'
        workspace = {"entrypoint": "main.py", "files": [
            {"path": "main.py", "kind": "source", "content": source}],
            "metric": "MAE", "baseline": "frozen baseline", "acceptance_criterion": "independent MAE",
            "representative_inputs": "frozen cases"}
        payload = {"open_questions": [], "approaches": [
            {"title": "Builder", "hypothesis": "Bounded candidate", "proposed_test": "Independently compare",
             "claims": [], "workspace": workspace}]}
        valid = json.dumps(payload)
        malformed = valid.replace("print(label)\\n", "print(label)\n", 1)
        self.assertNotEqual(malformed, valid)
        with self.assertRaises(LiteLLMRequestError) as rejected:
            LiteLLMResearchModels._parse(malformed, WorkspaceSpecialistResult)
        self.assertEqual(rejected.exception.reason, "invalid_json")
        instruction = _reviewed_workspace_json_instruction()
        self.assertIn("escape line breaks", instruction)
        self.assertIn("Do not change approved inputs", instruction)
        for reason in ("invalid_json", "output_truncated", "empty_output", "invalid_structure"):
            with self.subTest(reason=reason):
                correction = _reviewed_workspace_retry_instruction(reason)
                self.assertNotIn(instruction, correction)
                parsed = LiteLLMResearchModels._parse(valid, WorkspaceSpecialistResult)
                self.assertEqual(parsed.approaches[0].workspace.files[0].content, source)
        self.assertIn("not valid JSON", _reviewed_workspace_retry_instruction("invalid_json"))
        self.assertIn("truncated", _reviewed_workspace_retry_instruction("output_truncated"))

    def test_budget_stop_retains_public_evidence_without_fabricating_a_plan(self):
        source = {"id": "doc", "url": "https://docs.example.com/", "excerpt": "Prior work"}
        call = Mock(side_effect=ObjectiveModelBudgetExceeded("Approval required"))
        result = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Compare cost"},
            runtime=SimpleNamespace(plan_route_id="planner"), call=call, gather=lambda *_: [],
            alive=lambda: True, collect_public=lambda: ([source], []))
        self.assertEqual(result["research_status"], "awaiting_guidance")
        self.assertEqual(result["collected_public_sources"], [source])
        self.assertEqual(result["model_limits"], [{"reason": "model_budget_reached", "stage": "planning"}])
        self.assertIsNone(result["proposal"])
        self.assertIsNone(result["experiment_selection"])
        call.assert_called_once()

    def test_source_planner_advertises_real_limits_even_after_truncation(self):
        from pydantic import ValidationError

        attempts = []
        def call(_route, operation, request):
            attempts.append(operation)
            payload = json.loads(request.structured_input)
            contract = request.structured_contract
            fields = contract.model_json_schema()["properties"]
            limit = fields["success_criteria"]["items"]["maxLength"]
            self.assertEqual(payload["max_characters_per_field"]["success_criteria[]"], limit)
            self.assertIn("remain authoritative", payload["response_instruction"])
            self.assertIn("optional ones", payload["source_interface_instruction"])
            if operation == "plan":
                raise RejectedModelResponse("output_truncated")
            self.assertIn("omit optional details", payload["response_instruction"])
            draft = {"title": "Draft a tool", "interpretation": "Draft source only.", "questions": ["What interface?"],
                     "success_criteria": ["a" * (limit + 1)],
                     "specialists": [{"role": "Developer", "question": "Write the requested source.", "profile": "research"}]}
            with self.assertRaises(ValidationError) as invalid:
                contract.model_validate(draft)
            self.assertEqual(invalid.exception.errors()[0]["type"], "string_too_long")
            raise RejectedModelResponse("invalid_structure")

        receipt = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Draft code without running it.",
            "generate_workspace": True}, runtime=SimpleNamespace(plan_route_id="planner"), call=call,
            gather=lambda *_: [], alive=lambda: True)
        self.assertEqual(attempts, ["plan", "plan:concise"])
        self.assertIsNone(receipt["proposal"])
        self.assertEqual(receipt["model_limits"][0]["reason"], "invalid_structure")
        self.assertIsNone(receipt["experiment_selection"])

    def test_repeated_planner_rejection_stops_and_unknown_outcome_is_never_retried(self):
        runtime = SimpleNamespace(plan_route_id="planner")
        args = {"plan_id": uuid4(), "plan": {"objective": "Compare cost"}, "runtime": runtime,
                "gather": lambda *_: [], "alive": lambda: True}
        rejected = Mock(side_effect=[RejectedModelResponse("output_truncated"), RejectedModelResponse("invalid_json")])
        result = conduct_objective_study(**args, call=rejected)
        self.assertEqual([entry.args[1] for entry in rejected.call_args_list], ["plan", "plan:concise"])
        self.assertEqual(result["research_status"], "awaiting_guidance")
        self.assertEqual(result["model_limits"][0]["reason"], "invalid_json")
        uncertain = Mock(side_effect=OperationUncertainError("Unknown outcome"))
        with self.assertRaises(OperationUncertainError):
            conduct_objective_study(**args, call=uncertain)
        uncertain.assert_called_once()

    def test_public_discovery_with_no_reference_starts_only_at_approved_hosts(self):
        with patch("research.knowledge.public_references._fetch", return_value=("Public source excerpt", [])) as fetch:
            sources, issues = collect_public_references([], {"docs.example.com"}, objective="Estimate maintenance effort")
        fetch.assert_called_once_with("https://docs.example.com/", {"docs.example.com"}, objective="Estimate maintenance effort")
        self.assertEqual([source["url"] for source in sources], ["https://docs.example.com/"])
        self.assertEqual(issues, [])

    def test_hypothesis_ranking_keeps_the_stronger_evidence_and_preserves_related_proposals(self):
        result = SpecialistResult.model_validate({"open_questions": [], "approaches": [
            {"title": "A", "hypothesis": "Isolated test sessions preserve reproducible browser outcomes", "proposed_test": "Measure repeat runs", "claims": []},
            {"title": "B", "hypothesis": "Isolated test sessions preserve reproducible browser outcomes", "proposed_test": "Measure repeat runs", "claims": []},
        ]})
        ranked = prioritize_hypotheses([("agent", None, [], result, [{"matching_quotes": 0}, {"matching_quotes": 1}])], ["Repeatable tests"])
        self.assertEqual([item["title"] for item in ranked], ["B"])
        self.assertEqual(ranked[0]["variant_titles"], ["A"])
        self.assertEqual(ranked[0]["verification"], "unverified_hypothesis")
        opposite = result.approaches[1].model_copy(update={"hypothesis": "Isolated test sessions do not preserve reproducible browser outcomes"})
        result = result.model_copy(update={"approaches": [result.approaches[0], opposite]})
        ranked = prioritize_hypotheses([("agent", None, [], result, [{"matching_quotes": 0}, {"matching_quotes": 1}])], [])
        self.assertEqual([item["title"] for item in ranked], ["B", "A"])

    def test_workspace_records_portable_files_and_stable_lineage_without_execution(self):
        design = {"entrypoint": "src/merge.py", "metric": "Exact output agreement", "baseline": "In-memory sort",
                  "acceptance_criterion": "All public cases agree", "representative_inputs": "Empty, duplicate and large chunks",
                  "files": [{"path": "src/merge.py", "kind": "source", "content": "raise RuntimeError('never execute')"},
                            {"path": "tests/check.py", "kind": "test", "content": "assert True"}]}
        workspace = ExperimentalWorkspace.model_validate(design)
        original = workspace.manifest()
        self.assertEqual(ExperimentalWorkspace.verify_manifest(original, expected_version=original["version_sha256"]), workspace)
        for changed in (
            original | {"format_version": True},
            original | {"parent_sha256": "a" * 64},
            original | {"files": [original["files"][0] | {"content": "modified"}, *original["files"][1:]]},
            original | {"files": [original["files"][0] | {"sha256": "b" * 64}, *original["files"][1:]]},
        ):
            with self.subTest(changed=changed.keys()), self.assertRaises(ValueError):
                ExperimentalWorkspace.verify_manifest(changed, expected_version=original["version_sha256"])
        with self.assertRaises(ValueError):
            ExperimentalWorkspace.verify_manifest(original, expected_version="c" * 64)
        reordered = ExperimentalWorkspace.model_validate(design | {"files": list(reversed(design["files"]))})
        self.assertEqual(reordered.manifest(), original)
        self.assertEqual(reordered.manifest(original["version_sha256"])["workspace_sha256"], original["workspace_sha256"])
        self.assertNotEqual(reordered.manifest(original["version_sha256"])["version_sha256"], original["version_sha256"])
        for path in ("../secret", "src/NUL.py", "src/merge.py/tests.py", "SRC/MERGE.PY"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                ExperimentalWorkspace.model_validate(design | {"files": [*design["files"],
                    {"path": path, "kind": "development_data", "content": "test"}]})

    def test_greenfield_versions_are_persistable_and_parent_is_pinned_for_followup(self):
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "review"},
                                  specialist_route_by_logical_model={"review": "specialist"})
        parents = []
        objective = "Draft a stream merge tool. Its entrypoint takes an input path, an output path, and an optional artifact path."
        constraints = ["Write JSONL records in input order."]

        def call(route, operation, request):
            payload = json.loads(request.structured_input)
            self.assertEqual(payload["objective"], objective)
            self.assertEqual(payload["constraints"], constraints)
            self.assertNotIn("approved_python_package_selector", payload)
            self.assertNotIn("guest_contract", payload)
            instruction = payload["source_interface_instruction" if route == "planner" else "workspace_request"]
            self.assertIn("including optional ones", instruction)
            self.assertIn("output serialization", instruction)
            self.assertIn("State any unspecified or conflicting interface detail", instruction)
            self.assertIn("authorize no execution", instruction)
            if route == "planner":
                return ObjectiveProposal.model_validate({"title": "Deduplicate logs", "interpretation": "Compare merge behavior",
                    "questions": ["How should runs be merged?"], "success_criteria": ["Keep duplicate counts exact"],
                    "methodology": "Compare streaming merges using a bounded buffer and exact record preservation.",
                    "specialists": [{"role": "Merge designer", "question": "Compare streaming alternatives", "profile": "research"}]})
            self.assertIs(request.structured_contract, WorkspaceSpecialistResult)
            self.assertEqual(payload["methodology"],
                             "Compare streaming merges using a bounded buffer and exact record preservation.")
            parent = payload["parent_workspace"]
            parents.append(parent)
            return WorkspaceSpecialistResult.model_validate({"open_questions": [], "approaches": [{
                "title": "Merge prototype", "hypothesis": "A bounded buffer preserves ordering", "proposed_test": "Check two sorted partitions",
                "claims": [], "workspace": {"entrypoint": "merge.py", "metric": "Exact records", "baseline": "In-memory merge",
                    "acceptance_criterion": "No missing rows", "representative_inputs": "Empty and multi-run inputs",
                    "files": [{"path": "merge.py", "kind": "source", "content": "# version " + str(len(parents))}]}}]})

        receipt = conduct_objective_study(plan_id=uuid4(), plan={"objective": objective,
            "constraints": constraints, "generate_workspace": True}, runtime=runtime, call=call, gather=lambda *_: [], alive=lambda: True)
        first, followup = receipt["experimental_workspaces"]
        self.assertIsNone(parents[0])
        self.assertEqual(parents[1], first)
        self.assertEqual(followup["parent_sha256"], first["version_sha256"])
        self.assertNotEqual(followup["workspace_sha256"], first["workspace_sha256"])
        self.assertEqual(followup["execution_status"], "awaiting_isolated_runner")
        self.assertIsNone(receipt["experiment_selection"])

    def test_local_routes_require_native_development_and_never_require_a_rate_card(self):
        env = {"RECURSION_ENVIRONMENT": "development", "RECURSION_COMPOSE_PROJECT": "recursion-dev",
               "RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": "1", "OPENAI_API_KEY": "test-key",
               **{f"RECURSION_{role}_MODEL": "openai/exact-model" for role in ("PLANNER", "RESEARCH", "REASONING")}}
        dsn = "host=127.0.0.1 port=15432 dbname=recursion"
        self.assertFalse(local_objective_models_enabled({}, dsn))
        with patch("research.api.settings.Path.exists", return_value=False):
            self.assertTrue(local_objective_models_enabled(env, dsn))
            with self.assertRaises(ValueError):
                local_objective_models_enabled({**env, "RECURSION_COMPOSE_PROJECT": "recursion-v1-pilot"}, dsn)
            with self.assertRaises(ValueError):
                local_objective_models_enabled({**env, "RECURSION_ENVIRONMENT": "container"}, dsn)
        transport = Mock(return_value={"model": "exact-model", "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "choices": [{"message": {"content": json.dumps({"title": "Compare", "interpretation": "Compare policies.",
                "questions": ["Which policy works?"], "success_criteria": ["Improve accuracy"],
                "specialists": [{"role": "Policy reviewer", "question": "Which variables matter?", "profile": "research"}]})}}]})
        runtime = build_local_objective_runtime(env, completion_fn=transport)
        self.assertEqual([route.model for route in runtime.config.routes], ["openai/exact-model"] * 3)
        from research.intelligence.gateway import GatewayRequest

        request = GatewayRequest(kind="plan", structured_input="Compare allowed policies.",
                                 structured_contract=ObjectiveProposal, max_output_tokens=1000)
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        with self.assertRaisesRegex(PolicyDeniedError, "durable objective admission"):
            runtime.gateway.invoke(runtime.plan_route_id, request, scope=scope, operation_key="plan")
        transport.assert_not_called()
        admit = Mock()
        result = runtime.gateway.invoke(runtime.plan_route_id, request, scope=scope, operation_key="plan", admit_operation=admit)
        self.assertIsNone(admit.call_args.args[1])
        self.assertIsNone(admit.call_args.args[4])
        self.assertIsNone(result.cost_micros)
        self.assertEqual(result.usage.total_tokens, 120)
        self.assertEqual(transport.call_args.kwargs["model"], "openai/exact-model")
        self.assertEqual(transport.call_args.kwargs["fallbacks"], [])

    def test_decision_code_rejects_non_arithmetic_capabilities(self):
        benchmark = DecisionBenchmark.model_validate({
            "baseline": {"feature": "available", "minimum": 20, "at_or_above": False},
            "cases": [{"features": {"available": i, "demand": 2}, "expected": i < 2} for i in range(4)],
        })
        result = evaluate_decision_rule(benchmark, "available < demand")
        self.assertEqual((result["baseline_correct"], result["candidate_correct"]), (2, 4))
        self.assertEqual(result["operator"], "decision_expression_v1")
        for source in ("open('x')", "available.__class__", "x < 3", "2 ** available", "2 // 0 > 0", "available"):
            with self.subTest(source=source):
                self.assertEqual(evaluate_decision_rule(benchmark, source)["status"], "invalid_expression")

    def test_model_budget_and_unknown_prior_result_deny_before_transport(self):
        cursor, transport = Mock(), Mock()

        @contextmanager
        def transaction():
            yield cursor

        gateway = Mock()
        gateway.operation_digest.return_value = "a" * 64

        def invoke(route_id, request, *, scope, operation_key, admit_operation):
            admit_operation(SimpleNamespace(charge_class="verified_zero"), Mock(), None, 100, 0)
            return transport()

        gateway.invoke.side_effect = invoke
        runtime = SimpleNamespace(gateway=gateway, ledger=UsageLedger())
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        job = SimpleNamespace(id=uuid4(), fencing_token=7)
        calls = ObjectiveModelCalls(SimpleNamespace(_transaction=transaction), scope, uuid4(), job, "worker", runtime)
        cursor.fetchone.side_effect = [None, ({"model_execution": "verified_free"}, "running"), (6, 1000, 0)]
        with self.assertRaisesRegex(PolicyDeniedError, "budget is exhausted"):
            calls.invoke("approved", "plan", object())
        self.assertTrue(all("INSERT" not in statement.args[0] for statement in cursor.execute.call_args_list))
        transport.assert_not_called()
        gateway.invoke.reset_mock()
        cursor.fetchone.side_effect = [("a" * 64, None)]
        with self.assertRaises(OperationUncertainError):
            calls.invoke("approved", "plan", object())
        cursor.fetchone.side_effect = [("a" * 64, {"assignment": None, "output": None, "failure_reason": "invalid_json"})]
        with self.assertRaisesRegex(RejectedModelResponse, "invalid_json"):
            calls.invoke("approved", "plan", object())
        gateway.invoke.assert_not_called()

    def test_metered_route_requires_worker_opt_in_and_sufficient_positive_budget(self):
        cursor, transport = Mock(), Mock()

        @contextmanager
        def transaction():
            yield cursor

        gateway = Mock()
        gateway.operation_digest.return_value = "a" * 64
        card = Mock(version="exact-card")
        route = SimpleNamespace(charge_class="metered")

        def invoke(route_id, request, *, scope, operation_key, admit_operation):
            admit_operation(route, card, None, 100, 50)
            return transport()

        gateway.invoke.side_effect = invoke
        runtime = SimpleNamespace(gateway=gateway, ledger=UsageLedger())
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        job = SimpleNamespace(id=uuid4(), fencing_token=7)
        budget = {"model_execution": "approved_budget", "model_budget": {"max_spend_micros": 100}}
        with (
            patch("research.persistence.objective_model_calls.require_metered_objective_rate", return_value=(uuid4(), 500)),
            patch("research.persistence.objective_model_calls.price_quote", return_value=110),
        ):
            for enabled, reason in ((False, "no authorization"), (True, "remaining authorized budget")):
                cursor.fetchone.side_effect = [None, (budget, "running"), (0, 0, 0)]
                calls = ObjectiveModelCalls(SimpleNamespace(_transaction=transaction), scope, uuid4(), job, "worker", runtime,
                                            metered_enabled=enabled)
                with self.assertRaisesRegex(PolicyDeniedError, reason):
                    calls.invoke("paid-route", "plan", SimpleNamespace(output_allowance=200))
        transport.assert_not_called()
        self.assertTrue(all("INSERT" not in statement.args[0] for statement in cursor.execute.call_args_list))

    def test_paid_receipt_reserves_before_transport_and_accounts_for_reported_usage(self):
        cursor, gateway, ledger = Mock(rowcount=1), Mock(), UsageLedger()
        gateway.operation_digest.return_value = "a" * 64
        result = Mock()
        result.model_dump.return_value = {"summary": "candidate"}
        route = SimpleNamespace(charge_class="metered", provider="account")
        card = Mock(version="card-v1")

        @contextmanager
        def transaction():
            yield cursor

        def invoke(route_id, request, *, scope, operation_key, admit_operation):
            admit_operation(route, card, None, 100, 45)
            inserts = [call.args[1] for call in cursor.execute.call_args_list
                       if "INSERT INTO ar.objective_model_calls" in call.args[0]]
            self.assertEqual([receipt[7:9] for receipt in inserts], [(700, 80)])
            ledger.record("plan", "paid-model", 100, 20, "provider", provider_charge_micros=35)
            return SimpleNamespace(result=result)

        gateway.invoke.side_effect = invoke
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        budget = {"model_execution": "approved_budget", "model_budget": {"max_spend_micros": 100}}
        cursor.fetchone.side_effect = [None, (budget, "running"), (8, 1400, 0)]
        calls = ObjectiveModelCalls(
            SimpleNamespace(_transaction=transaction), scope, uuid4(), SimpleNamespace(id=uuid4(), fencing_token=7),
            "worker", SimpleNamespace(gateway=gateway, ledger=ledger), metered_enabled=True,
        )
        with (
            patch("research.persistence.objective_model_calls.require_metered_objective_rate", return_value=(uuid4(), 500)),
            patch("research.persistence.objective_model_calls.price_quote", side_effect=[80, 32]),
            patch("research.persistence.objective_model_calls.lock_request_token_windows", return_value=()),
        ):
            self.assertIs(calls.invoke("paid-route", "plan", SimpleNamespace(output_allowance=200)), result)
        settlements = [call.args[1] for call in cursor.execute.call_args_list
                       if "UPDATE ar.objective_model_calls" in call.args[0]]
        self.assertEqual([receipt[:4] for receipt in settlements], [(120, 35, 35, "provider")])
        self.assertFalse(any("INSERT INTO ar.provider_route_suspensions" in call.args[0]
                             for call in cursor.execute.call_args_list))

    def test_passage_selection_is_contiguous_and_bounded(self):
        from research.knowledge.public_references import _passage
        text = "header " * 500 + "Durable memory protects agent history. " + "footer " * 500
        excerpt = _passage(text, "durable agent memory")
        self.assertIn("Durable memory protects agent history.", excerpt)
        self.assertIn(excerpt, text)
        self.assertLessEqual(len(excerpt), 2200)

    def test_one_bounded_html_read_has_distinct_exact_distant_passages(self):
        from hashlib import sha256

        claims = (
            "Readers see committed rows without competing for writers' row locks.",
            "Advisory locks depend on cooperating clients and release at transaction end.",
            "Consistent ordering helps prevent deadlocks between competing writers.",
        )
        filler = "<p>" + "neutral filler " * 130 + "</p>"
        page = "<article>" + filler + filler.join(f"<p>{claim}</p>" for claim in claims) + filler + "</article>"
        response = Mock(status=200)
        response.headers.get_content_type.return_value = "text/html"
        response.getheader.return_value = "identity"
        response.read.return_value = page.encode()
        host = "docs.example.com"
        url = f"https://{host}/page"
        with (
            patch("research.knowledge.public_references.socket.getaddrinfo",
                  return_value=[(None, None, None, None, ("8.8.8.8", 443))]),
            patch("research.knowledge.public_references._PinnedConnection") as connection,
        ):
            connection.return_value.getresponse.return_value = response
            evidence, issues = collect_public_references([url], {host}, objective="Compare locking",
                passage_goals=("Readers committed rows", "Advisory cooperating clients", "Prevent deadlocks ordering"))
        self.assertEqual(issues, [])
        self.assertEqual(len(evidence), 3)
        self.assertEqual(len({item["id"] for item in evidence}), 3)
        self.assertTrue(all(item["url"] == url for item in evidence))
        self.assertEqual([sum(claim in row["excerpt"] for row in evidence) for claim in claims], [1, 1, 1])
        self.assertTrue(all(item["excerpt_sha256"] == sha256(item["excerpt"].encode()).hexdigest()
                            for item in evidence))
        self.assertLessEqual(sum(len(item["excerpt"]) for item in evidence), 2200)
        response.read.assert_called_once_with(131072)
        connection.assert_called_once()

    def test_additional_passages_do_not_displace_other_approved_pages(self):
        host = "docs.example.com"
        urls = [f"https://{host}/{part}" for part in ("first", "second", "third")]
        with patch("research.knowledge.public_references._fetch", side_effect=[
            (("first", "second passage", "third passage"), []), ("second page", []), ("third page", []),
        ]) as fetch:
            evidence, issues = collect_public_references(urls, {host}, passage_goals=("first", "second"))
        self.assertEqual(issues, [])
        self.assertEqual([row["url"] for row in evidence], urls)
        self.assertEqual(fetch.call_count, 3)

    def test_unreadable_reference_does_not_turn_navigation_into_evidence(self):
        with patch("research.knowledge.public_references._fetch", return_value=("", [])):
            evidence, issues = collect_public_references(["https://docs.example.com/page"], {"docs.example.com"})
        self.assertEqual(evidence, [])
        self.assertEqual(issues[0]["reason"], "no_readable_passage")

    def test_public_reference_does_not_connect_to_a_private_resolution_or_redirect(self):
        approved = frozenset({"public.example"})
        with (
            patch("research.knowledge.public_references.socket.getaddrinfo",
                  return_value=[(None, None, None, None, ("127.0.0.1", 443))]),
            patch("research.knowledge.public_references._PinnedConnection") as connection,
        ):
            evidence, errors = collect_public_references(
                ["https://public.example/page", "https://elsewhere.example/page", "https://public.example/?token=probe"], approved)
            self.assertEqual(len(errors), 3)
            self.assertEqual(evidence, [])
            connection.assert_not_called()
        response = Mock(status=302)
        response.headers.get_content_type.return_value = "text/html"
        with (
            patch("research.knowledge.public_references.socket.getaddrinfo",
                  return_value=[(None, None, None, None, ("8.8.8.8", 443))]),
            patch("research.knowledge.public_references._PinnedConnection") as connection,
        ):
            connection.return_value.__enter__.return_value.getresponse.return_value = response
            evidence, errors = collect_public_references(["https://public.example/page"], approved)
            self.assertEqual((len(evidence), len(errors)), (0, 1))
            connection.assert_called_once()
            response.read.assert_not_called()

    def test_public_discovery_follows_only_relevant_same_host_links(self):
        host = "public.example"
        seed, link = f"https://{host}/guide", f"https://{host}/scheduling"
        with patch("research.knowledge.public_references._fetch") as fetch:
            fetch.side_effect = [
                ("A guide to scheduling policies.", [("/scheduling", "Scheduling policy"), ("/unrelated", "Unrelated"),
                                                    ("https://other.example/scheduling", "Scheduling elsewhere")]),
                ("Focused evidence about scheduling.", []),
            ]
            evidence, unresolved = collect_public_references([seed], frozenset({host, "other.example"}), objective="Compare scheduling policies")
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [seed, link])
        self.assertEqual([item["url"] for item in evidence], [seed, link])
        self.assertEqual(unresolved, [])

    def test_parallel_specialists_use_scoped_evidence_and_admit_one_gap_followup(self):
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "search", "reasoning": "reason"},
                                  specialist_route_by_logical_model={"search": "investigate", "reason": "explain"})
        source = {"id": "project-source", "name": "Public design notes", "excerpt": "Stable ordering preserves the first appearance."}
        workload = DecisionBenchmark.model_validate({
            "baseline": {"feature": "priority", "minimum": 20, "at_or_above": True},
            "cases": [{"features": {"priority": i}, "expected": i >= 2} for i in range(4)],
        })
        seen = []
        barrier = Barrier(2, timeout=5)

        def call(route, operation, request):
            seen.append((route, operation))
            payload = json.loads(request.structured_input)
            self.assertNotIn("cases", payload["experiment"])
            if route == "planner":
                return ObjectiveProposal.model_validate({
                    "title": "Compare scheduling policies", "interpretation": "Evaluate feasible ordering choices.",
                    "questions": ["What does ordering preserve?"], "success_criteria": ["Document trade-offs"],
                    "specialists": [
                        {"role": "Ordering reviewer", "question": "Review stable ordering", "profile": "research"},
                        {"role": "Scheduling reviewer", "question": "Review fair scheduling", "profile": "reasoning"},
                    ],
                })
            role = payload["specialist"]["role"]
            if role != "Follow-up reviewer":
                barrier.wait()
            self.assertEqual(payload["evidence"], [source])
            return SpecialistResult.model_validate({
                "approaches": [{"title": role, "hypothesis": "Preserve input order", "proposed_test": "Compare ordering",
                                "decision_rule": {"feature": "priority", "minimum": 2 if role == "Follow-up reviewer" else 1,
                                                  "at_or_above": True},
                                "claims": [{"claim": "Order is stable", "evidence_id": "project-source",
                                            "quote": ("Stable ordering preserves the first appearance." if role == "Follow-up reviewer"
                                                      else "Fabricated sentence absent from the source.")}]}],
                "open_questions": ["Can this scale?"],
                "followup": {"role": "Follow-up reviewer", "question": "Verify the original quotation", "profile": "reasoning"},
            })

        receipt = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Compare scheduling policies",
            "decision_benchmark": workload.model_dump()},
            runtime=runtime, call=call, gather=lambda *_: [source], alive=lambda: True)
        self.assertEqual(len(seen), 4)
        self.assertEqual({row[0] for row in seen}, {"planner", "investigate", "explain"})
        self.assertEqual([row["matching_quotes"] for row in receipt["citation_audit"]], [0, 0, 1])
        self.assertTrue(all(audit["experiment_executed"] for audit in receipt["citation_audit"]))
        self.assertEqual([(item["experiment"]["baseline_correct"], item["experiment"]["candidate_correct"])
                          for item in receipt["citation_audit"]], [(2, 3), (2, 3), (2, 4)])
        self.assertEqual(receipt["adaptive_decision"]["role"], "Follow-up reviewer")

    def test_measured_failure_creates_a_specialist_without_a_model_suggestion(self):
        runtime = SimpleNamespace(plan_route_id="planner", model_profiles={"research": "search"},
                                  specialist_route_by_logical_model={"search": "investigate"})
        source = {"id": "notes", "excerpt": "Capacity is measured in whole units."}
        seen = []

        def call(route, operation, request):
            payload = json.loads(request.structured_input)
            self.assertFalse({"cases", "validation_cases", "holdout_cases"} & payload["experiment"].keys())
            if route == "planner":
                return ObjectiveProposal.model_validate({
                    "title": "Capacity decisions", "interpretation": "Find a better cutoff.",
                    "questions": ["Which cutoff fits?"], "success_criteria": ["Improve against the baseline."],
                    "specialists": [{"role": "Capacity analyst", "question": "Propose a cutoff", "profile": "research"}],
                })
            role = payload["specialist"]["role"]
            seen.append(role)
            if role == "Experimental follow-up":
                self.assertEqual(payload["earlier_audit"][0]["experiment"]["status"], "no_development_gain")
            return SpecialistResult.model_validate({
                "open_questions": [],
                "approaches": [{"title": role, "hypothesis": "Improve accuracy", "proposed_test": "Count correct cases",
                    "decision_rule": {"feature": "capacity", "minimum": 2 if len(seen) == 2 else 3, "at_or_above": True},
                    "claims": [{"claim": "Integer capacity", "evidence_id": "notes", "quote": source["excerpt"]}]}],
            })

        receipt = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Improve capacity decisions",
            "decision_benchmark": {"baseline": {"feature": "capacity", "minimum": 3, "at_or_above": True},
                "cases": [{"features": {"capacity": i}, "expected": i >= 2} for i in range(4)],
                "validation_cases": [{"features": {"capacity": i}, "expected": i >= 2} for i in (-4, -3, 5, 6)],
                "holdout_cases": [{"features": {"capacity": i}, "expected": i >= 2} for i in (-6, -5, 7, 8)]}},
            runtime=runtime, call=call, gather=lambda *_: [source], alive=lambda: True)
        self.assertEqual(seen, ["Capacity analyst", "Experimental follow-up"])
        self.assertEqual([entry["experiment"]["candidate_correct"] for entry in receipt["citation_audit"]], [3, 4])
        self.assertEqual(receipt["experiment_selection"]["selected_approach"], "Experimental follow-up")
        self.assertEqual(receipt["experiment_selection"]["candidate_sha256"],
                         receipt["citation_audit"][-1]["experiment"]["candidate_sha256"])
        self.assertEqual(receipt["experiment_selection"]["status"], "no_qualifying_candidate")
        self.assertEqual(receipt["experiment_selection"]["validation"]["status"], "no_development_gain")
        self.assertNotIn("holdout", receipt["experiment_selection"])

        seen.clear()
        def partition(zone):
            return [{"features": {"capacity": i, "zone": zone}, "expected": i >= 2} for i in range(4)]

        confirmed = conduct_objective_study(plan_id=uuid4(), plan={"objective": "Improve capacity decisions",
            "decision_benchmark": {"baseline": {"feature": "capacity", "minimum": 3, "at_or_above": True},
                "cases": partition(1), "validation_cases": partition(2), "holdout_cases": partition(3)}},
            runtime=runtime, call=call, gather=lambda *_: [source], alive=lambda: True)
        selected = confirmed["experiment_selection"]
        self.assertEqual(selected["status"], "confirmed_decision_improvement")
        self.assertEqual(selected["holdout"]["candidate_correct"], 4)
        self.assertEqual(len({selected["cohort_sha256"], selected["validation"]["cohort_sha256"],
                              selected["holdout"]["cohort_sha256"]}), 3)

    def test_runtime_uses_only_supported_model_placeholders_and_requires_a_value(self):
        data = {"routes": [{"model": "${RECURSION_PLANNER_MODEL}"}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Set RECURSION_PLANNER_MODEL"):
                load_model_runtime_config(path, environ={})
            with self.assertRaisesRegex(ValueError, "invalid model runtime config fields"):
                load_model_runtime_config(path, environ={"RECURSION_PLANNER_MODEL": "example/approved"})
