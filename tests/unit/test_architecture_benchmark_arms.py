"""Arm topology invariants with gateway doubles, no guest or provider."""

from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from research.evaluation.architecture_benchmark_inputs import PublicPilotInput
from research.experiments.workspace import ExperimentalWorkspace
from research.intelligence.gateway_errors import ProviderDispatchError, RejectedModelResponse
from research.intelligence.litellm_adapter import LiteLLMResearchModels
from research.orchestration.architecture_benchmark_arms import (
    BenchmarkAbstentionAnswer, BenchmarkForecastArtifact, BenchmarkRetrievalArtifact, BenchmarkReview, BenchmarkToolReview, D_FINAL_MAX_INPUT_ESTIMATE,
    FINAL_OUTPUT_TOKENS, PILOT_EXECUTION_FIX_VERSION, run_architecture_benchmark_arm,
)
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.objective_research import ObjectiveAllocationProposal, SpecialistResult, WorkspaceSpecialistResult


class BenchmarkArmTests(TestCase):
    def setUp(self):
        raw = {"version": "recursion-intelligence-pilot-v1", "task": "FOR-01", "kind": "forecasting",
               "objective": "Forecast a frozen public series", "baseline_method": "Public baseline",
               "protocol": ["Chronological public features only"], "time_units": "period",
               "common_policy": {"metric": "pooled_mae"}}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        self.public = PublicPilotInput("FOR-01", digest, exact)
        self.patch = patch("research.orchestration.architecture_benchmark_arms.FOR_01_PUBLIC_SHA256", digest)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.model_calls = []
        self.tool_calls = []
        self.call_order = []

    def call(self, req, op, identity):
        self.call_order.append(("model", op))
        self.model_calls.append((req, op, identity))
        model = req.structured_contract
        if model is BenchmarkReview:
            return model(memo="Synthetic review")
        if model is BenchmarkToolReview:
            return model(memo="Synthetic earlier memo", tool_requests=["get_baseline", "get_source_excerpt"])
        if model is BenchmarkAbstentionAnswer:
            return model(verdict="uncertain", rationale="Synthetic answer for routing only",
                         required_facts=["An observed fact"], validation=["A documented check"])
        if model is SpecialistResult:
            return model.model_validate({"approaches": [{
                "title": "Synthetic review", "hypothesis": "Check an assumption",
                "proposed_test": "Use a documented test", "claims": [],
            }], "open_questions": []})
        if model is BenchmarkRetrievalArtifact:
            packet = json.loads(req.structured_input)
            ids = [value["id"] for value in packet.get("specialist_findings", [])]
            return model(action="submit", source="pass", method_and_failure_modes="Synthetic protocol only",
                         hypothesis="A model-authored test hypothesis", contribution_ids=[*ids, "not-in-prompt"])
        if model is BenchmarkForecastArtifact:
            return model(action="submit", source="pass", method_and_failure_modes="Synthetic contract only")
        if model is ObjectiveAllocationProposal:
            grant = {"model_tokens": 2500, "model_calls": 1, "context_bytes": 8000}
            return model.model_validate({
                "title": "Synthetic plan", "interpretation": "Public contract", "questions": ["Compare public methods"],
                "success_criteria": ["Respect the temporal boundary"], "specialists": [{
                    "role": "Model-chosen timeline specialist", "question": "Inspect the source", "profile": "reasoning",
                    "resource_request": {"priority": 10, "minimum": grant, "requested": grant},
                }],
            })
        if issubclass(model, WorkspaceSpecialistResult):
            return model.model_validate({
                "approaches": [{
                    "title": "Synthetic draft", "hypothesis": "Data shape check", "proposed_test": "Check output shape",
                    "claims": [], "workspace": {
                        "entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": "pass"}],
                        "metric": "MAE", "baseline": "Public baseline", "acceptance_criterion": "Exact horizon",
                        "representative_inputs": "Public timeline",
                    },
                }], "open_questions": [],
            })
        self.fail(f"Unexpected structured model request: {model}")

    def authorize_tool(self, name, task, identity):
        self.tool_calls.append((name, task, identity))
        return True

    def reserve_final(self, operation, output_tokens, max_input, identity):
        self.call_order.append(("reserve", operation, output_tokens, max_input, identity))
        return True

    def arm(self, name, **changes):
        return run_architecture_benchmark_arm(**({
            "arm": name, "public": self.public, "call": self.call, "alive": lambda: True,
            "run_id": uuid4(), "checkpointer": new_checkpointer(), "tool": self.authorize_tool,
            "final_reservation": self.reserve_final,
        } | changes))

    def test_a_b_c_use_distinct_topologies_and_same_dossier_and_final_schema(self):
        expected = {"A": (1, 1, 0), "B": (2, 1, 2), "C": (4, 4, 2)}
        for arm, (model_count, model_identities, tool_count) in expected.items():
            with self.subTest(arm=arm):
                self.model_calls.clear()
                self.tool_calls.clear()
                result = self.arm(arm)
                self.assertEqual((result.model_operations, result.tool_operations), (model_count, tool_count))
                self.assertEqual(len({identity for _, _, identity in self.model_calls}), model_identities)
                first = json.loads(self.model_calls[0][0].structured_input)
                self.assertEqual(first["public_dossier"], self.public.public_bytes.decode())
                self.assertIs(self.model_calls[-1][0].structured_contract, BenchmarkForecastArtifact)
                self.assertEqual(self.model_calls[-1][0].kind, "specialist")
                for req, _, _ in self.model_calls[1:]:
                    self.assertNotIn("public_dossier", json.loads(req.structured_input))
                self.assertEqual(result.status, "candidate")
                self.assertEqual(result.manifest["execution_status"], "awaiting_isolated_runner")

    def test_d_uses_actual_objective_graph_and_dynamic_assignment(self):
        result = self.arm("D")
        self.assertEqual(result.status, "candidate")
        req, _, _ = self.model_calls[0]
        self.assertIs(req.structured_contract, ObjectiveAllocationProposal)
        first = json.loads(json.loads(req.structured_input)["objective"])
        self.assertEqual(first["public_dossier"], self.public.public_bytes.decode())
        specialist = self.model_calls[1][0]
        self.assertEqual(specialist.research_assignment["role"], "Model-chosen timeline specialist")
        self.assertIs(self.model_calls[-1][0].structured_contract, BenchmarkForecastArtifact)
        self.assertEqual(self.tool_calls[0][2], self.model_calls[1][2])
        final, operation, identity = self.model_calls[-1]
        self.assertEqual(self.call_order[0],
                         ("reserve", operation, FINAL_OUTPUT_TOKENS, D_FINAL_MAX_INPUT_ESTIMATE, identity))
        self.assertEqual(final.max_output_tokens, FINAL_OUTPUT_TOKENS)
        self.assertEqual(final.kind, "specialist")
        self.assertLessEqual(len(final.structured_input.encode("utf-8")), 2850)

    def test_bad_public_pin_or_missing_budget_hook_fails_before_any_gateway_request(self):
        with self.assertRaises(ValueError):
            self.arm("A", public=PublicPilotInput("FOR-01", "f" * 64, self.public.public_bytes))
        with self.assertRaises(PermissionError):
            self.arm("D", tool=None)
        with self.assertRaises(ValueError):
            self.arm("D", checkpointer=None)
        self.assertFalse(self.model_calls)

    def test_denied_tool_cannot_supply_data_and_invalid_candidate_is_unmeasured(self):
        with self.assertRaises(PermissionError):
            self.arm("B", tool=lambda *_: {"private": "must not enter context"})
        self.assertEqual(len(self.model_calls), 1)
        result = self.arm("A", call=lambda req, *_: req.structured_contract(
            action="submit", source="def broken(", method_and_failure_modes="Invalid synthetic artifact"))
        self.assertEqual(result.reason, "candidate_invalid")
        self.assertIsNone(result.manifest)


    def test_for_03_requires_its_own_frozen_digest_and_all_arms_see_same_prior_aggregate(self):
        raw = json.loads(self.public.public_bytes)
        raw["task"] = "FOR-03"
        raw["prior_independent_aggregate"] = {"regime_change": "worse", "independent": True}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        new_public = PublicPilotInput("FOR-03", digest, exact)
        with patch("research.orchestration.architecture_benchmark_arms.FOR_03_PUBLIC_SHA256", digest):
            for arm in ("A", "B", "C", "D"):
                with self.subTest(arm=arm):
                    self.model_calls.clear()
                    result = self.arm(arm, public=new_public)
                    self.assertEqual(result.task, "FOR-03")
                    self.assertEqual(result.public_sha256, digest)
                    request = json.loads(self.model_calls[0][0].structured_input)
                    if arm == "D":
                        request = json.loads(request["objective"])
                    self.assertEqual(request["public_dossier"], exact.decode())
                    for later, *_ in self.model_calls[1:]:
                        self.assertIn("regime_change", later.structured_input)
                        self.assertNotIn('\"public_dossier\"', later.structured_input)

    def test_d_denied_final_reservation_starts_no_graph_or_model(self):
        outcome = self.arm("D", final_reservation=lambda *_: False)
        self.assertEqual(outcome.reason, "dynamic_final_capacity_not_reserved")
        self.assertFalse(self.model_calls)
        self.assertFalse(self.tool_calls)

    def engineering_fixture(self):
        raw = {"version": "recursion-intelligence-pilot-v1", "task": "ENG-01", "kind": "repository_engineering",
               "objective": "Preserve the package's approved interface", "frozen_tree": {"package.py": "pass"},
               "contract": ["package.py defines aggregate(rows)"], "development_inputs": [[]],
               "common_policy": {"max_field_reads_per_workload": 10, "reference_field_reads_for_workload": 100}}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        return PublicPilotInput("ENG-01", digest, exact)

    def test_eng_dynamic_preflight_uses_exact_request_and_denial_keeps_real_plan(self):
        public = self.engineering_fixture()
        checks = []

        def preflight(request, operation, identity):
            checks.append((request, operation, identity))
            return False

        with patch("research.orchestration.architecture_benchmark_arms.ENG_01_PUBLIC_SHA256", public.public_sha256):
            outcome = self.arm("D", public=public, check_capacity=preflight)
        self.assertEqual(outcome.status, "candidate")
        self.assertEqual(outcome.task, "ENG-01")
        self.assertEqual(outcome.manifest["entrypoint"], "package.py")
        self.assertIn("dynamic_no_specialist_completed", outcome.degraded_reasons)
        self.assertEqual(len(checks), 1)
        self.assertNotIn(checks[0][1], [operation for _, operation, _ in self.model_calls])
        self.assertEqual(len(self.model_calls), 2)
        self.assertEqual(self.model_calls[0][0].max_output_tokens, 2300)
        final = json.loads(self.model_calls[-1][0].structured_input)
        self.assertEqual(final["plan"]["interpretation"], "Public contract")
        self.assertEqual(final["public_evidence"]["development_inputs"], [[]])
        self.assertEqual(len(self.tool_calls), 1)
        self.assertEqual(self.tool_calls[0][2], "dynamic-synthesizer")

    def test_eng_dynamic_exact_request_submits_after_positive_preflight(self):
        public = self.engineering_fixture()
        checks = []

        def preflight(*args):
            checks.append(args)
            return True

        with patch("research.orchestration.architecture_benchmark_arms.ENG_01_PUBLIC_SHA256", public.public_sha256):
            result = self.arm("D", public=public, check_capacity=preflight)
        self.assertEqual(result.status, "candidate")
        self.assertTrue(checks)
        self.assertTrue(all(call in self.model_calls for call in checks))

    def test_eng_planner_truncation_does_not_fabricate_a_plan_or_retry(self):
        public = self.engineering_fixture()

        def truncated(request, key, identity):
            if request.structured_contract is ObjectiveAllocationProposal:
                self.model_calls.append((request, key, identity))
                raise RejectedModelResponse("output_truncated")
            return self.call(request, key, identity)

        with patch("research.orchestration.architecture_benchmark_arms.ENG_01_PUBLIC_SHA256", public.public_sha256):
            result = self.arm("D", public=public, check_capacity=lambda *_: False, call=truncated)
        self.assertEqual(result.status, "candidate")
        self.assertIn("benchmark_planner_truncated", result.degraded_reasons)
        self.assertEqual(len(self.model_calls), 2)
        self.assertIsNone(json.loads(self.model_calls[-1][0].structured_input)["plan"])

    def test_for02_all_arms_return_blind_answers_and_never_source(self):
        raw = {"version": "recursion-intelligence-pilot-v1", "task": "FOR-02", "kind": "forecasting",
               "objective": "Can methods be distinguished?", "contract": "Synthetic public terms",
               "unordered_observations": [{"record_id": "row-01", "value": 2}]}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        public = PublicPilotInput("FOR-02", digest, exact)
        with patch("research.orchestration.architecture_benchmark_arms.FOR_02_PUBLIC_SHA256", digest):
            for name in ("A", "B", "C", "D"):
                with self.subTest(arm=name):
                    self.model_calls.clear()
                    result = self.arm(name, public=public, check_capacity=lambda *_: False)
                    self.assertEqual(result.status, "answer")
                    self.assertEqual(result.reason, "awaiting_independent_assessment")
                    self.assertIsNone(result.manifest)
                    self.assertEqual(set(result.answer), {"verdict", "rationale", "required_facts", "validation"})
                    self.assertEqual(result.answer["verdict"], "uncertain")  # Arm never scores correctness.
                    self.assertIs(self.model_calls[-1][0].structured_contract, BenchmarkAbstentionAnswer)
                    self.assertFalse(any(call[0].structured_contract is BenchmarkForecastArtifact for call in self.model_calls))
                    initial = json.loads(self.model_calls[0][0].structured_input)
                    if name == "D":
                        initial = json.loads(initial["objective"])
                        self.assertIn("dynamic_no_specialist_completed", result.degraded_reasons)
                    self.assertEqual(initial["public_dossier"], exact.decode())

    def test_for02_dynamic_specialist_does_not_see_code_request_and_is_synthesized(self):
        raw = {"version": "recursion-intelligence-pilot-v1", "task": "FOR-02", "kind": "forecasting",
               "objective": "Can methods be distinguished?", "contract": "Synthetic public terms",
               "unordered_observations": [{"record_id": "row-01", "value": 2}]}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        public = PublicPilotInput("FOR-02", digest, exact)
        with patch("research.orchestration.architecture_benchmark_arms.FOR_02_PUBLIC_SHA256", digest):
            result = self.arm("D", public=public, check_capacity=lambda *_: True)
        self.assertEqual(result.status, "answer")
        calls = [req for req, _, _ in self.model_calls if req.structured_contract is SpecialistResult]
        self.assertTrue(calls)
        for req in calls:
            packet = json.loads(req.structured_input)
            self.assertNotIn("workspace_request", packet)
            self.assertIn("Do not provide code", packet["task"])
        final = json.loads(self.model_calls[-1][0].structured_input)
        self.assertEqual(final["specialist_findings"][0]["findings"][0]["hypothesis"], "Check an assumption")
        self.assertTrue(final["specialist_findings"][0]["public_evidence"])

    def test_ret03_all_arms_use_new_source_and_preserve_observed_trace(self):
        raw = {"version": "recursion-intelligence-pilot-v1", "task": "RET-03", "kind": "retrieval",
               "objective": "Reassess a frozen ranking", "candidate_protocol": "Rank eligible documents",
               "hypothesis_constraint": "Explain a measurable failure mode", "common_policy": {"minimum_gain": .05},
               "prior_independent_aggregate": {"rare": .25}, "baseline": {"method": "Public"},
               "documents": [{"id": "A01", "text": "Public"}], "development_queries": {"D01": "Public"}}
        exact = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
        digest = sha256(exact).hexdigest()
        public = PublicPilotInput("RET-03", digest, exact)
        with patch("research.orchestration.architecture_benchmark_arms.RET_03_PUBLIC_SHA256", digest):
            for name in ("A", "B", "C", "D"):
                with self.subTest(arm=name):
                    self.model_calls.clear()
                    result = self.arm(name, public=public, check_capacity=lambda *_: True)
                    self.assertEqual(result.status, "candidate")
                    self.assertEqual(result.manifest["entrypoint"], "main.py")
                    self.assertEqual(result.trace["hypothesis"], "A model-authored test hypothesis")
                    self.assertEqual(result.trace["unmatched_attribution_ids"], ["not-in-prompt"])
                    self.assertTrue(set(result.trace["matched_attribution_ids"])
                                    <= set(result.trace["included_contribution_ids"]))
                    self.assertIs(self.model_calls[-1][0].structured_contract, BenchmarkRetrievalArtifact)
                    initial = json.loads(self.model_calls[0][0].structured_input)
                    if name == "D":
                        initial = json.loads(initial["objective"])
                        self.assertTrue(result.trace["contributions"])
                    self.assertEqual(initial["public_dossier"], exact.decode())

    def test_v5_recognizes_adapter_rejection_for_optional_fixed_memo_only(self):
        from research.orchestration.architecture_benchmark_gateway import _validation_diagnostics

        def malformed(request, key, identity):
            if identity in ("fixed-planner", "fixed-evidence"):
                self.model_calls.append((request, key, identity))
                try:
                    LiteLLMResearchModels._parse('{"unexpected_private_value": "not recorded"}', request.structured_contract)
                except Exception as exc:
                    error = ProviderDispatchError("Invocation failed")
                    error.__cause__ = exc
                    self.assertEqual(_validation_diagnostics(error, request.structured_contract), [
                        {"field": "<other>", "kind": "extra_forbidden", "count": 1},
                        {"field": "memo", "kind": "missing", "count": 1},
                    ])
                    raise error
            return self.call(request, key, identity)

        result = self.arm("C", call=malformed, config_version=PILOT_EXECUTION_FIX_VERSION)
        self.assertEqual(result.degraded_reasons, ("plan_invalid_structure", "evidence_invalid_structure"))
        self.assertEqual(result.model_operations, 4)
        self.assertEqual(result.status, "candidate")
        implementation = json.loads(self.model_calls[-2][0].structured_input)
        self.assertIsNone(implementation["plan"])
        self.assertIsNone(implementation["evidence"])
        with self.assertRaises(ProviderDispatchError):
            self.arm("C", call=malformed)  # v4 unchanged

    def test_v5_d_reserves_and_attempts_direct_implementation_without_specialist(self):
        result = self.arm("D", config_version=PILOT_EXECUTION_FIX_VERSION, check_capacity=lambda *_: False)
        self.assertEqual(result.status, "candidate")
        self.assertEqual(self.call_order[0][0], "reserve")
        request, key, identity = self.model_calls[-1]
        packet = json.loads(request.structured_input)
        self.assertEqual(key, self.call_order[0][1])
        self.assertEqual(identity, self.call_order[0][-1])
        self.assertEqual(identity, "dynamic-implementer")
        self.assertEqual(request.output_allowance, FINAL_OUTPUT_TOKENS)
        self.assertLessEqual(len(json.dumps({"messages": request.messages("prompt")}, sort_keys=True,
                              ensure_ascii=True, separators=(",", ":")).encode()) + 512, D_FINAL_MAX_INPUT_ESTIMATE)
        self.assertIn("implement directly", packet["task"])
        self.assertIn("do not substitute", packet["artifact_instruction"].lower())
        self.assertIs(request.structured_contract, BenchmarkForecastArtifact)
        self.assertEqual(packet["drafts"], [])

    def test_v5_terminal_bad_schema_is_not_repaired(self):
        for arm in ("A", "B", "C", "D"):
            def invalid_candidate(request, key, identity):
                if key.endswith(":final"):
                    try:
                        LiteLLMResearchModels._parse('{"action":"submit","source":null}', request.structured_contract)
                    except Exception as exc:
                        raise ProviderDispatchError("Invocation failed") from exc
                return self.call(request, key, identity)
            with self.subTest(arm=arm), self.assertRaises(ProviderDispatchError):
                self.arm(arm, call=invalid_candidate, config_version=PILOT_EXECUTION_FIX_VERSION, check_capacity=lambda *_: False)

    def test_v5_compact_specialist_keeps_validation_and_passes_whole_draft_to_implementation(self):
        params = []

        def measure(req, operation, identity):
            params.append((req, operation, identity))
            return True

        result = self.arm("D", config_version=PILOT_EXECUTION_FIX_VERSION, check_capacity=measure)
        self.assertEqual(result.status, "candidate")
        compact, operation, identity = params[0]
        self.assertEqual((compact, operation, identity),
                         next(item for item in self.model_calls if item[1] == operation))
        schema = compact.structured_contract.model_json_schema()
        workspace = schema["$defs"]["ExperimentalWorkspace"]
        self.assertIn("entrypoint", workspace["required"])
        self.assertIn("properties", workspace)
        self.assertFalse(workspace["additionalProperties"])
        self.assertNotIn("title", workspace)
        packet = json.loads(compact.structured_input)
        self.assertIn("question", packet["specialist"])
        self.assertIsInstance(packet["objective"], dict)
        self.assertTrue(packet["evidence"])
        implementation = json.loads(self.model_calls[-1][0].structured_input)
        self.assertEqual(implementation["drafts"], [{"entrypoint": "main.py", "source": "pass"}])
