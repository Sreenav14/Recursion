"""Static objective validation and revision-to-resource-request flow."""

import json
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from research.experiments.workspace import ExperimentalWorkspace
from research.kernel.research_contracts import ObjectiveModelBudget
from research.orchestration.objective_completeness import (
    ObjectiveRequirements,
    approved_python_resource_requirements,
    assess_objective_workspace,
)
from research.orchestration.objective_research import conduct_objective_study


REQUIREMENTS = {
    "requirements": [
        {"id": "convert-input", "category": "function", "expectation": "Convert incoming project records",
         "source_path": "main.py", "symbol": "convert"},
        {"id": "stable-order", "category": "algorithm", "expectation": "Produce stable ordering",
         "source_path": "main.py"},
        {"id": "independent-score", "category": "evaluation", "expectation": "Approved independent comparison"},
        {"id": "vm-budget", "category": "resource", "expectation": "Approved one isolated execution"},
        {"id": "entry-file", "category": "deliverable", "expectation": "Provide a runnable program", "source_path": "main.py"},
        {"id": "example-data", "category": "dataset", "expectation": "Bind scoped sample records"},
    ],
    "evaluation": {"metric": "Exact matches", "baseline": "Current order", "workload": "Project records",
                   "direction": "higher", "acceptance": "At least one additional exact match"},
    "no_dependency_reason": "Python standard library handles ordering.",
}


def workspace(source):
    return {"entrypoint": "main.py", "files": [{"path": "main.py", "kind": "source", "content": source}],
            "metric": "Exact matches", "baseline": "Current order", "acceptance_criterion": "One extra match",
            "representative_inputs": "Project records"}


class ObjectiveCompletenessTest(TestCase):
    def test_guest_contract_shares_only_verified_calendar_metadata(self):
        from research.evaluation.reference_manifests import SEASONAL_LAG
        from research.orchestration.objective_research import _guest_contract

        reference = SimpleNamespace(method=SEASONAL_LAG, period=6, k=None)
        contract = _guest_contract(None, reference, {"name": "Demand", "manifest_sha256": "private"})
        self.assertIn("Demand", contract)
        self.assertIn("6 months earlier", contract)
        self.assertNotIn("private", contract)
        self.assertNotIn("chronological split", _guest_contract(object(), None))

    def test_selected_scalar_requires_exact_approved_pins_and_shares_safe_schema(self):
        from uuid import UUID
        from research.orchestration.objective_research import _approved_selected_scalar, _guest_contract

        version = UUID(int=1)
        schema = {"features": ["volume", "age"], "target": "strength",
                  "units": ["m3", "days", "MPa"], "group_indices": [0]}
        selector = {"dataset": "dataset-" + version.hex, "reference_baseline": "reference-" + "c" * 40,
                    "metric": "mae", "k": None}
        plan = {"development_dataset": {"version_id": str(version), "manifest_sha256": "b" * 64},
                "python_reference_baseline": {"artifact_sha256": "c" * 64, "artifact_id": str(UUID(int=2)),
                                              "media_type": "application/json", "object_version": "test-version"},
                "verified_input_schema": schema}
        selected = _approved_selected_scalar(plan, selector)
        self.assertTrue(selected)
        contract = _guest_contract(None, None, verified_input_schema=schema, selected_scalar=selected)
        scalar_contract = _guest_contract(object(), None)
        for phrase in ("exactly two arrays", "training row has sample_id", "it has no target",
                       "finite numbers only", "development-row order"):
            self.assertIn(phrase, contract)
            self.assertIn(phrase, scalar_contract)
        self.assertIn('"features":["volume","age"]', contract)
        self.assertIn('"target":"strength"', contract)
        self.assertIn('"units":["m3","days","MPa"]', contract)
        self.assertNotIn("test-version", contract)
        for strayed_plan, strayed_selector in (
            (plan, selector | {"dataset": "dataset-" + UUID(int=9).hex}),
            (plan, selector | {"reference_baseline": "reference-" + "d" * 40}),
            (plan | {"verified_input_schema": None}, selector),
        ):
            with self.assertRaises(ValueError):
                _approved_selected_scalar(strayed_plan, strayed_selector)

    def test_compact_approved_plan_validates_dependency_choice_before_expansion(self):
        from research.orchestration.objective_research import ApprovedSelectedScalarWorkspacePlan

        dependency = {"id": "external-lib", "category": "dependency", "expectation": "Extra library"}
        base = {"title": "Candidate plan", "interpretation": "Implement the objective.",
                "questions": ["What works?"], "success_criteria": ["Valid predictions."],
                "specialists": [{"role": "Builder", "question": "Implement the candidate.", "profile": "reasoning"}],
                "uses_approved_package": True,
                "design": {"source_path": "main.py", "function": "Predict", "algorithm": "Fit",
                           "deliverable": "Source"},
                "extra_requirements": [], "no_dependency_reason": "The approved standard library suffices."}
        self.assertTrue(ApprovedSelectedScalarWorkspacePlan.model_validate(base).uses_approved_package)
        ApprovedSelectedScalarWorkspacePlan.model_validate(
            base | {"extra_requirements": [dependency], "no_dependency_reason": None})
        for bad in (base | {"extra_requirements": [dependency]}, base | {"no_dependency_reason": None}):
            with self.assertRaisesRegex(ValueError, "List genuine extra dependencies"):
                ApprovedSelectedScalarWorkspacePlan.model_validate(bad)
        unsupported = ApprovedSelectedScalarWorkspacePlan.model_validate(
            base | {"uses_approved_package": False, "design": None,
                    "extra_requirements": [dependency], "no_dependency_reason": None})
        self.assertFalse(unsupported.uses_approved_package)

    def assess(self, source, **overrides):
        manifest = ExperimentalWorkspace.model_validate(workspace(source)).manifest()
        return assess_objective_workspace(**({
            "requirements": ObjectiveRequirements.model_validate(REQUIREMENTS), "manifest": manifest,
            "expected_version": manifest["version_sha256"],
        } | overrides))

    def test_structure_and_external_approval_are_separate(self):
        source = "def convert(records):\n    raise NotImplementedError()"
        result = self.assess(source)
        self.assertEqual(result["next_action"], "request_resources")
        self.assertEqual(result["structural_check"], "passed")
        self.assertEqual({item["id"] for item in result["missing_resources"]},
                         {"example-data", "independent-score", "vm-budget"})
        privileged = self.assess(source, approved_resource_ids=frozenset(
            {"example-data", "independent-score", "vm-budget"}))
        self.assertEqual(privileged["status"], "ready_for_admission_review")
        self.assertFalse(privileged["semantics_verified"])
        self.assertFalse(privileged["independent_evaluation_measured"])

    def test_algorithm_with_generated_cases_does_not_require_a_conventional_dataset(self):
        requirements = ObjectiveRequirements.model_validate(REQUIREMENTS | {
            "requirements": [entry for entry in REQUIREMENTS["requirements"] if entry["category"] != "dataset"],
            "no_dataset_reason": "The independent checker generates permutations and compares exact outputs.",
        })
        result = self.assess("def convert(records):\n    return sorted(records)", requirements=requirements,
                             approved_resource_ids=frozenset({"independent-score", "vm-budget"}))
        self.assertEqual(result["status"], "ready_for_admission_review")
        self.assertEqual(result["missing_resources"], [])
        self.assertFalse(result["independent_evaluation_measured"])

    def test_incomplete_or_malformed_workspace_cannot_pass(self):
        self.assertEqual(self.assess("x = 1")["findings"][0]["code"], "declared_symbol_missing")
        self.assertEqual(self.assess("def invalid(")["findings"][0]["code"], "python_syntax_invalid")
        self.assertEqual(self.assess("x = 1", requirements=None)["next_action"], "investigate")
        self.assertEqual(self.assess("x = 1", expected_version="a" * 64)["findings"][0]["code"],
                         "manifest_not_pinned")

    def test_diagnostics_report_locations_without_echoing_code_or_running_it(self):
        result = self.assess("def convert(records):\n    return records\nreturn 'private content'",
                             diagnostic_feedback=True)
        issue = result["findings"][0]
        self.assertEqual((issue["code"], issue["line"]), ("python_syntax_invalid", 3))
        self.assertNotIn("private content", json.dumps(result))
        result = self.assess("raise RuntimeError('must not execute')\ndef convert(records): return records",
                             diagnostic_feedback=True)
        self.assertEqual(result["structural_check"], "passed")
        source = "def convert(records):\n    raise NotImplementedError('private content')"
        issue = self.assess(source, diagnostic_feedback=True)["findings"][0]
        self.assertEqual(issue["code"], "required_function_unimplemented")
        self.assertEqual(issue["symbol"], "convert")
        self.assertNotIn("private content", json.dumps(issue))
        self.assertEqual(self.assess(source)["findings"], [])

    def test_python_loader_diagnoses_environment_mismatch_without_installing_packages(self):
        selector = {"dataset": "sample-registry", "reference_baseline": "existing-reference",
                    "resource_profile": "authorized-develop", "metric": "mae", "k": None,
                    "minimum_improvement": 0.06}
        approved = approved_python_resource_requirements(selector)
        files = workspace("import json\nfrom helpers import order\ndef convert(rows): return order(rows)")
        files["files"].append({"path": "helpers.py", "kind": "source", "content": "def order(rows): return rows"})

        def inspect():
            manifest = ExperimentalWorkspace.model_validate(files).manifest()
            return self.assess("pass", manifest=manifest, expected_version=manifest["version_sha256"],
                               approved_requirements=approved, diagnostic_feedback=True)

        self.assertEqual(inspect()["findings"], [])
        files["files"][1]["kind"] = "test"
        files["files"].append({"path": "requirements.txt", "kind": "dependencies", "content": "private-package"})
        files["files"][0]["content"] += "\nfrom .other import foo\nimport package_outside_profile"
        result = inspect()
        self.assertEqual(result["next_action"], "revise_workspace")
        self.assertEqual({finding["code"] for finding in result["findings"]}, {
            "test_module_not_staged", "unsupported_python_workspace_file", "undeclared_python_dependency",
            "relative_entrypoint_import",
        })
        self.assertNotIn("private-package", json.dumps(result))
        files["files"][0]["content"] = "\n".join(f"import package_{i}" for i in range(100))
        result = inspect()
        self.assertEqual(result["findings"][-1]["code"], "additional_findings")
        self.assertLess(len(json.dumps(result["findings"])), 4096)

    def test_objective_study_revises_missing_symbol_then_requests_resources(self):
        runtime = SimpleNamespace(plan_route_id="route", model_profiles={"reasoning": "reasoner"},
                                  specialist_route_by_logical_model={"reasoner": "route"})
        observed = []

        def call(_route, _key, request):
            payload = json.loads(request.structured_input)
            observed.append(payload)

            if request.kind == "plan":
                raw = {"title": "Study record conversion", "interpretation": "Convert entries",
                       "questions": ["What should the program convert?"], "success_criteria": ["Match known values"],
                       "specialists": [{"role": "Builder", "question": "Design record conversion", "profile": "reasoning"}],
                       "execution_requirements": REQUIREMENTS}
            else:
                source = ("def convert(records):\n    return sorted(records)"
                          if payload.get("parent_workspace") else "def partial():\n    return 1")
                raw = {"approaches": [{"title": "Conversion candidate", "hypothesis": "A stable transform",
                                       "proposed_test": "Compare both outputs", "claims": [], "workspace": workspace(source)}],
                       "open_questions": []}
            return request.structured_contract.model_validate(raw)

        study = conduct_objective_study(
            plan_id=uuid4(), plan={"objective": "Design an auditable record conversion",
                                   "generate_workspace": True, "require_objective_completeness": True},
            runtime=runtime, call=call, gather=lambda *_: [], alive=lambda: True,
            budget=ObjectiveModelBudget(max_iterations=1),
        )
        review = study["objective_completeness"]
        self.assertEqual(review["next_action"], "request_resources")
        self.assertEqual([item["next_action"] for item in review["workspaces"]],
                         ["revise_workspace", "request_resources"])
        self.assertIn("objective_execution_requirements", observed[1])
        self.assertEqual(observed[2]["earlier_audit"][-1]["objective_completeness_findings"][0]["code"],
                         "declared_symbol_missing")
        self.assertEqual(study["experimental_workspaces"][1]["parent_sha256"],
                         study["experimental_workspaces"][0]["version_sha256"])
        self.assertEqual(study["execution_status"], "blocked")


    def test_run_view_reports_completeness_not_evaluator_wait_when_all_candidates_blocked(self):
        from research.persistence.research_runs import _python_candidate_blocker

        digest = "a" * 64
        checked = {"workspace_version_sha256": digest, "status": "blocked"}
        evidence = {"experimental_workspaces": [{"version_sha256": digest}],
                    "objective_completeness": {"version": 1, "workspaces": [checked]}}
        self.assertEqual(_python_candidate_blocker(evidence, {}), "objective_workspace_incomplete")
        checked["status"] = "ready_for_admission_review"
        self.assertEqual(_python_candidate_blocker(evidence, {}), "object_evaluation_review_required")
        checked["workspace_version_sha256"] = "b" * 64
        self.assertEqual(_python_candidate_blocker(evidence, {}), "objective_workspace_incomplete")


    def test_approved_selector_binds_only_exact_requirements_and_reaches_builder(self):
        from research.intelligence.gateway_errors import RejectedModelResponse
        from research.orchestration.objective_research import ObjectivePythonDraftProposal

        runtime = SimpleNamespace(plan_route_id="route", model_profiles={"reasoning": "reasoner"},
                                  specialist_route_by_logical_model={"reasoner": "route"})
        selector = {"dataset": "sample-registry", "reference_baseline": "existing-reference",
                    "resource_profile": "authorized-develop", "metric": "mae", "k": None,
                    "minimum_improvement": 0.06}

        structural = [row for row in REQUIREMENTS["requirements"]
                      if row["category"] in {"function", "algorithm", "deliverable"}]

        def study(extra=(), source="def convert(records): return records", *, fits=True, truncates=False,
                  scalar_metric=None, invalid_scalar=False, metered=False, mixed_routes=False,
                  disable_aggregate_token_cap=False, max_calls=None, omit_empty_prerequisites=False,
                  planner_error=None, objective="Design an auditable conversion", custom_scalar=False, builder_invalid=False, boundary=False,
                  initial_context_denial=False, reviewed_boundary=False, overlong_criterion=False, compact_case=None):
            runtime.config = SimpleNamespace(routes=(
                SimpleNamespace(charge_class="metered" if metered else "verified_zero",
                                route_id="route", model="example/model", feature="plan"),
                *((SimpleNamespace(charge_class="metered", route_id="unused", model="example/other",
                                   feature="plan"),) if mixed_routes else ())))
            approved = selector | {"metric": scalar_metric} if scalar_metric else selector
            custom_plan = {}
            if scalar_metric:
                custom_plan["python_execution_resources"] = dict(
                    vcpus=1, memory_bytes=256*1024**2, overlay_bytes=128*1024**2,
                    wall_seconds=37, command_seconds=9, cpu_seconds=3, address_space_bytes=128*1024**2,
                    open_files=32, processes=16, max_file_bytes=8192, max_dataset_bytes=4096,
                    max_prediction_bytes=512, max_artifact_bytes=0, max_artifacts=0,
                    artifact_retention_seconds=0, max_log_bytes=512, max_evaluation_samples=4,
                    max_candidates_per_sample=1, max_evaluation_bytes=4096)
            if custom_scalar:
                version, artifact = uuid4(), uuid4()
                approved = approved | {"dataset": "dataset-" + version.hex,
                                       "reference_baseline": "reference-" + "d" * 40}
                custom_plan = {
                    "development_dataset": {"version_id": str(version), "manifest_sha256": "e" * 64},
                    "python_reference_baseline": {"artifact_id": str(artifact), "artifact_sha256": "d" * 64,
                                                  "media_type": "application/json", "object_version": "test-version"},
                    "verified_input_schema": {"features": ["length", "width"], "target": "area",
                                              "units": ["m", "m", "m2"], "group_indices": [0]},
                }
            reviewed_criteria = ["Keep this independently approved criterion in the workspace."]
            if overlong_criterion:
                reviewed_criteria = ["Validate training-only fitting and untouched development labels. " * 4 + "Record ordered predictions."]
            if reviewed_boundary or overlong_criterion or compact_case:
                custom_plan["objective_understanding"] = {"interpretation": {
                    "intent": "Design an auditable conversion", "problem": "Specify a reproducible conversion",
                    "expected_outcomes": ["Correct output"], "deliverables": ["Python source"],
                    "declared_constraints": [], "explicit_constraint_quotes": [], "inferred_constraints": [],
                    "assumptions": [], "unspecified_information": [], "success_criteria": reviewed_criteria,
                    "clarifying_questions": [],
                }}
            grants = approved_python_resource_requirements(approved)
            reference = ({
                "format": "supervised-scalar-development-v1",
                "method": ("constant-training-mean-v1" if scalar_metric == "rmse"
                           else "constant-training-median-v1"),
                "metric": scalar_metric, "feature_sha256": "1" * 64, "training_sha256": "2" * 64,
                "training_count": 8, "development_count": 4, "workspace_version_sha256": "3" * 64,
                "manifest_sha256": "4" * 64,
            } if scalar_metric else {})
            if invalid_scalar:
                reference["metric"] = "mae"
                reference["method"] = "constant-training-median-v1"
            observed = []
            budget = ObjectiveModelBudget(
                max_iterations=0, max_tokens=24000, max_calls=max_calls,
                disable_aggregate_token_cap=True if disable_aggregate_token_cap else None,
            )

            def call(_route, key, request):
                share = 4 if request.kind == "plan" else 3
                expected = (8192 if request.kind != "plan" and disable_aggregate_token_cap and metered
                            and scalar_metric is not None else budget.max_tokens // share)
                self.assertEqual(request.max_output_tokens, expected)
                payload = json.loads(request.structured_input)
                observed.append(payload)
                if compact_case and request.kind == "specialist":
                    self.assertEqual(request.structured_input, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                    self.assertEqual(payload["objective_understanding"]["interpretation"]["success_criteria"], reviewed_criteria)
                if request.kind == "plan":
                    self.assertEqual(request.output_allowance, request.max_output_tokens)
                    if custom_scalar:
                        from research.orchestration.objective_research import ApprovedSelectedScalarWorkspacePlan
                        self.assertIs(request.structured_contract, ApprovedSelectedScalarWorkspacePlan)
                        self.assertIn("max_characters_per_field", payload)
                    schema = request.structured_contract.model_json_schema()
                    question_limit = schema["properties"]["questions"]["items"]["maxLength"]
                    self.assertEqual(payload["max_characters_per_field"]["questions[]"], question_limit)
                    self.assertIn(f"Each entry in questions must be at most {question_limit} characters", payload["task"])
                    self.assertIn("Keep the objective and constraints authoritative", payload["task"])
                    criteria_limit = schema["properties"]["success_criteria"]["items"]["maxLength"]
                    self.assertIn(f"Each entry in success_criteria must be at most {criteria_limit} characters",
                                  payload["task"])
                    self.assertIn("these labels do not replace the full saved success criteria", payload["task"])
                    self.assertLess(len(json.dumps(schema)), len(json.dumps(ObjectivePythonDraftProposal.model_json_schema())))
                    self.assertNotIn("python_evaluation_proposal", schema["properties"])
                    if truncates and key == "plan":
                        raise RejectedModelResponse("output_truncated")
                    if planner_error is not None:
                        if planner_error == "value-free":
                            from pydantic import ValidationError

                            try:
                                request.structured_contract.model_validate({
                                    "questions": ["sensitive-provider-value"], "specialists": None,
                                    "private-output-key": "another-sensitive-value",
                                })
                            except ValidationError as exc:
                                raise RejectedModelResponse("invalid_structure") from exc
                        raise planner_error
                    raw = {"title": "Record conversion", "interpretation": "Convert entries",
                           "questions": ["What should the program convert?"], "success_criteria": ["Convert"],
                           "specialists": [{"role": "Builder", "question": "Design conversion", "profile": "reasoning"}],
                           "uses_approved_package": fits, "extra_requirements": list(extra),
                           "design": {"source_path": "main.py", "symbol": "convert",
                                      **{r["category"]: r["expectation"] for r in structural}} if fits else None,
                           "no_dependency_reason": REQUIREMENTS["no_dependency_reason"]}
                    if omit_empty_prerequisites:
                        raw.pop("extra_requirements")
                    if overlong_criterion:
                        self.assertEqual(criteria_limit, 240)
                        if key.endswith(":concise"):
                            self.assertIn("provide one evaluation criterion", payload["task"])
                            raw["success_criteria"] = ["Check fitting boundaries and prediction order."]
                        else:
                            from pydantic import ValidationError
                            from research.intelligence.litellm_adapter import LiteLLMResearchModels, LiteLLMRequestError

                            raw["success_criteria"] = reviewed_criteria
                            with self.assertRaises(LiteLLMRequestError) as rejected:
                                LiteLLMResearchModels._parse(json.dumps(raw), request.structured_contract)
                            self.assertEqual(rejected.exception.reason, "invalid_structure")
                            cause = rejected.exception.__cause__
                            self.assertIsInstance(cause, ValidationError)
                            error, = cause.errors(include_input=False)
                            self.assertEqual((error["loc"], error["type"]),
                                             (("success_criteria", 0), "string_too_long"))
                            raise RejectedModelResponse("invalid_structure") from rejected.exception
                else:
                    if builder_invalid:
                        if not key.endswith(":concise"):
                            from research.intelligence.litellm_adapter import LiteLLMResearchModels, LiteLLMRequestError

                            with self.assertRaises(LiteLLMRequestError) as malformed:
                                LiteLLMResearchModels._parse('{"approaches":[', request.structured_contract)
                            raise RejectedModelResponse(malformed.exception.reason)
                        self.assertIn("previous response was not valid JSON", payload["response_instruction"])
                        self.assertEqual(payload["approved_python_package_selector"], approved)
                        self.assertIn("escape line breaks", payload["workspace_request"])
                        self.assertEqual(payload["workspace_request"], observed[-2]["workspace_request"])
                    raw = {"approaches": [{"title": "Candidate", "hypothesis": "A transform",
                                           "proposed_test": "Compare outputs", "claims": [],
                                           "workspace": workspace(source)}], "open_questions": []}
                return request.structured_contract.model_validate(raw)

            from contextlib import nullcontext
            from unittest.mock import patch

            from research.agents.resource_allocation import pack_agent_context

            context_cap = None

            def tight_specialist_pack(payload, **limits):
                nonlocal context_cap
                if "workspace_request" in payload:
                    raw_size = len(json.dumps(payload, ensure_ascii=False))
                    if context_cap is None:
                        context_cap = 1 if initial_context_denial else raw_size + 150
                    limits["max_text_chars"] = context_cap
                    if compact_case:
                        compact_size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                        self.assertGreater(raw_size, compact_size)
                        self.assertIs(limits.get("compact_json"), compact_case != "legacy")
                        limits["max_text_chars"] = compact_size - (compact_case == "oversize")
                    if reviewed_boundary:
                        self.assertNotIn("criteria", payload)
                        self.assertEqual(payload["objective_understanding"]["interpretation"]["success_criteria"],
                                         reviewed_criteria)
                        limits["max_text_chars"] = raw_size
                        with self.assertRaises(ValueError):
                            pack_agent_context(payload | {"criteria": reviewed_criteria}, **limits)
                        legacy_bindings = dict(payload)
                        legacy_bindings.pop("approved_resource_requirement_ids")
                        legacy_bindings["approved_resource_requirements"] = [
                            item.model_dump(include={"id", "category", "expectation"}) for item in grants
                        ]
                        with self.assertRaises(ValueError):
                            pack_agent_context(legacy_bindings, **limits)
                return pack_agent_context(payload, **limits)

            packing = patch("research.orchestration.objective_research.pack_agent_context",
                            side_effect=tight_specialist_pack) if boundary or initial_context_denial or reviewed_boundary or compact_case else nullcontext()
            with packing:
                result = conduct_objective_study(
                    plan_id=uuid4(), plan={"objective": objective,
                                     "generate_workspace": True, "require_objective_completeness": True,
                                     "python_evaluation_draft": True, "approved_python_package_selector": approved,
                                     **({"python_scalar_reference": reference, "verified_input_schema": {
                                         "features": ["length", "width"], "target": "area",
                                         "units": ["m", "m", "m2"], "group_indices": [0],
                                         "private": "never-forward-this",
                                     }} if scalar_metric else {}), **custom_plan},
                runtime=runtime, call=call, gather=lambda *_: [], alive=lambda: True,
                    budget=budget, share_findings=1 if boundary or initial_context_denial or reviewed_boundary or compact_case else 0,
                    reviewed_builder_prompt_version=1 if compact_case in ("fit", "oversize") else None,
                )
            if overlong_criterion:
                self.assertEqual(len(observed), 3)
                retry, = result["response_retries"]
                self.assertEqual((retry["reason"], retry["status"]), ("invalid_structure", "succeeded"))
                self.assertEqual(retry["schema_diagnostics"], [
                    {"field": "success_criteria", "kind": "string_too_long", "count": 1}
                ])
                self.assertEqual(observed[-1]["objective_understanding"]["interpretation"]["success_criteria"],
                                 reviewed_criteria)
            if compact_case in ("oversize", "legacy"):
                self.assertEqual(len(observed), 1)
                self.assertEqual(result["model_limits"][0]["budget_gate"], "route_context")
                return None
            if initial_context_denial:
                self.assertEqual(len(observed), 1)  # Planner only, no builder dispatch.
                self.assertFalse(result["response_retries"])
                self.assertFalse(result["objective_completeness"]["workspaces"])
                limit, = result["model_limits"]
                size = limit.pop("context_size")
                self.assertEqual(limit, {
                    "reason": "model_budget_reached", "stage": "specialist",
                    "role": "Builder", "budget_gate": "route_context",
                })
                self.assertEqual(set(size), {"required_chars", "limit_chars"})
                self.assertEqual(size["limit_chars"], 1)
                self.assertGreater(size["required_chars"], 1)
                return None
            if boundary:
                retry, = result["response_retries"]
                self.assertEqual(retry["status"], "succeeded")
            if builder_invalid and max_calls == 2:
                self.assertEqual(len(observed), 2)  # No third provider call.
                retry, = result["response_retries"]
                self.assertEqual((retry["status"], retry["budget_gate"], retry["reason"]),
                                 ("budget_denied", "aggregate_calls", "invalid_json"))
                self.assertFalse(result["objective_completeness"]["workspaces"])
                return
            if metered and scalar_metric and truncates:
                self.assertEqual(len(observed), 1)
                self.assertIn("shortest valid JSON", observed[0]["response_instruction"])
                self.assertEqual(result["objective_completeness"]["workspaces"], [])
                return None
            if not fits or any(row["id"] == "approved-dataset" for row in extra):
                self.assertEqual(len(observed), 1)
                self.assertEqual(result["objective_completeness"]["workspaces"], [])
                return None
            if planner_error is not None:
                self.assertEqual(result["proposal_origin"], "approved_package_builder_fallback")
                limit = result["model_limits"][0]
                self.assertEqual((limit["stage"], limit["reason"]), ("planning", "invalid_structure"))
                if planner_error == "value-free":
                    self.assertLessEqual(len(limit["schema_diagnostics"]), 8)
                    self.assertIn({"field": "<other>", "kind": "extra_forbidden", "count": 1},
                                  limit["schema_diagnostics"])
                    self.assertNotIn("private-output-key", str(limit))
                    self.assertNotIn("sensitive", str(limit))
                self.assertFalse(result["response_retries"])
            self.assertEqual(len(observed), 2 + int(truncates) + int(builder_invalid) + int(overlong_criterion))
            self.assertEqual(result["proposal"]["python_evaluation_proposal"],
                             approved | {"workload": "Approved development cohort"})
            self.assertEqual(observed[-1]["approved_python_package_selector"], approved)
            request = observed[-1]["workspace_request"]
            self.assertIn(observed[0]["guest_contract"], request)
            self.assertIn("sys.argv[2]", observed[0]["guest_contract"])
            self.assertIn("the independent evaluator owns scoring", request)
            if scalar_metric:
                self.assertIn("3s CPU, 9s command", request)
                self.assertIn("full approved input", request)
                self.assertIn("reuse shared intermediates", request)
                self.assertIn("do not change the evaluation", request)
                self.assertIn("strict UTF-8 JSON array of finite numbers only", request)
                self.assertIn('"features":["length","width"]', request)
                self.assertIn('"group_indices":[0]', request)
                self.assertIn("Training rows: 8; development predictions required: 4", request)
                self.assertIn(reference["method"], request)
                self.assertNotIn("never-forward-this", request)
                self.assertNotIn("training_sha256", observed[-1])
                self.assertNotIn("python_scalar_reference", observed[-1])
                self.assertIn("A development row has sample_id and features only", request)
                self.assertIn("A training row has sample_id, features (ordered numeric list), and target", request)
            elif custom_scalar:
                self.assertIn("A development row has sample_id and features only", request)
                self.assertIn('"features":["length","width"]', request)
                self.assertIn('"units":["m","m","m2"]', request)
                self.assertNotIn("test-version", request)
            else:
                self.assertNotIn("A development row has sample_id and features only", request)
            self.assertEqual(observed[-1]["required_workspace_paths"], ["main.py"])
            builder = observed[-1]
            self.assertNotIn("approved_resource_requirements", builder)
            self.assertEqual(builder["approved_resource_requirement_ids"], [item.id for item in grants])
            requirements_by_id = {row["id"]: row for row in builder["objective_execution_requirements"]["requirements"]}
            self.assertEqual([requirements_by_id[key] for key in builder["approved_resource_requirement_ids"]],
                             [item.model_dump(mode="json") for item in grants])
            return result["objective_completeness"]["workspaces"][0]

        self.assertEqual(study(custom_scalar=True, metered=True)["status"], "ready_for_admission_review")
        self.assertEqual(study(custom_scalar=True, metered=True, builder_invalid=True)["status"],
                         "ready_for_admission_review")
        self.assertEqual(study(custom_scalar=True, metered=True, builder_invalid=True, boundary=True)["status"],
                         "ready_for_admission_review")
        study(custom_scalar=True, metered=True, builder_invalid=True, max_calls=2)
        study(custom_scalar=True, metered=True, initial_context_denial=True)
        self.assertEqual(study(custom_scalar=True, metered=True, reviewed_boundary=True)["status"],
                         "ready_for_admission_review")
        self.assertEqual(study(custom_scalar=True, metered=True, overlong_criterion=True)["status"],
                         "ready_for_admission_review")
        for compact_case in ("fit", "oversize", "legacy"):
            with self.subTest(compact_case=compact_case):
                result = study(custom_scalar=True, metered=True, compact_case=compact_case)
                self.assertEqual(result["status"] if result else None,
                                 "ready_for_admission_review" if compact_case == "fit" else None)
        exact = study()
        self.assertEqual(exact["status"], "ready_for_admission_review")
        self.assertFalse(exact["independent_evaluation_measured"])
        self.assertFalse(exact["semantics_verified"])
        self.assertEqual(study(truncates=True)["status"], "ready_for_admission_review")
        self.assertIsNone(study(scalar_metric="mae", metered=True, truncates=True))
        self.assertEqual(study(scalar_metric="mae", mixed_routes=True, truncates=True)["status"],
                         "ready_for_admission_review")
        self.assertEqual(study(scalar_metric="mae", metered=True)["status"], "ready_for_admission_review")
        self.assertEqual(study(scalar_metric="mae", metered=True, planner_error=RejectedModelResponse(
            "invalid_structure"))["status"], "ready_for_admission_review")
        self.assertEqual(study(scalar_metric="mae", metered=True, planner_error="value-free")["status"],
                         "ready_for_admission_review")
        from research.intelligence.gateway_errors import PolicyDeniedError, ProviderDispatchError
        for error in (PolicyDeniedError("blocked"), ProviderDispatchError("uncertain")):
            with self.assertRaises(type(error)):
                study(scalar_metric="mae", metered=True, planner_error=error)
        study(scalar_metric="mae", metered=True, omit_empty_prerequisites=True)
        self.assertEqual(study(scalar_metric="mae", metered=True, disable_aggregate_token_cap=True,
                               max_calls=None)["status"],
                         "ready_for_admission_review")
        self.assertIsNone(study(scalar_metric="mae", metered=True, disable_aggregate_token_cap=True,
                                max_calls=None, truncates=True))
        self.assertEqual(study(scalar_metric="mae")["status"], "ready_for_admission_review")
        self.assertEqual(study(scalar_metric="rmse", objective="Forecast daily unit demand")["status"],
                         "ready_for_admission_review")
        with self.assertRaisesRegex(ValueError, "does not match the approved evaluation"):
            study(scalar_metric="rmse", invalid_scalar=True)
        self.assertIsNone(study(fits=False))
        self.assertIsNone(study(extra=[{"id": "approved-dataset", "category": "dataset",
                                        "expectation": "some-other-dataset"}]))
        extra = study(extra=[{"id": "extra-memory", "category": "resource",
                              "expectation": "Upgrade to a different compute environment"}])
        self.assertEqual([item["id"] for item in extra["missing_resources"]], ["extra-memory"])
        wrong_path = study(source="def partial(records): return records")
        self.assertEqual(wrong_path["next_action"], "revise_workspace")
        self.assertEqual(wrong_path["missing_resources"], [])
