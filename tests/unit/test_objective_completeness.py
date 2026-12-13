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
                  scalar_metric=None, invalid_scalar=False, objective="Design an auditable conversion"):
            approved = selector | {"metric": scalar_metric} if scalar_metric else selector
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

            def call(_route, key, request):
                payload = json.loads(request.structured_input)
                observed.append(payload)
                if request.kind == "plan":
                    self.assertEqual(request.output_allowance, 1800)
                    schema = request.structured_contract.model_json_schema()
                    self.assertLess(len(json.dumps(schema)), len(json.dumps(ObjectivePythonDraftProposal.model_json_schema())))
                    self.assertNotIn("python_evaluation_proposal", schema["properties"])
                    if truncates and key == "plan":
                        raise RejectedModelResponse("output_truncated")
                    raw = {"title": "Record conversion", "interpretation": "Convert entries",
                           "questions": ["What should the program convert?"], "success_criteria": ["Convert"],
                           "specialists": [{"role": "Builder", "question": "Design conversion", "profile": "reasoning"}],
                           "uses_approved_package": fits, "workspace_requirements": [*structural, *extra],
                           "no_dependency_reason": REQUIREMENTS["no_dependency_reason"]}
                else:
                    raw = {"approaches": [{"title": "Candidate", "hypothesis": "A transform",
                                           "proposed_test": "Compare outputs", "claims": [],
                                           "workspace": workspace(source)}], "open_questions": []}
                return request.structured_contract.model_validate(raw)

            result = conduct_objective_study(
                plan_id=uuid4(), plan={"objective": objective,
                                     "generate_workspace": True, "require_objective_completeness": True,
                                     "python_evaluation_draft": True, "approved_python_package_selector": approved,
                                     **({"python_scalar_reference": reference} if scalar_metric else {})},
                runtime=runtime, call=call, gather=lambda *_: [], alive=lambda: True,
                budget=ObjectiveModelBudget(max_iterations=0),
            )
            if not fits or any(row["id"] == "approved-dataset" for row in extra):
                self.assertEqual(len(observed), 1)
                self.assertEqual(result["objective_completeness"]["workspaces"], [])
                return None
            self.assertEqual(len(observed), 3 if truncates else 2)
            self.assertEqual(result["proposal"]["python_evaluation_proposal"],
                             approved | {"workload": "Approved development cohort"})
            self.assertEqual(observed[-1]["approved_python_package_selector"], approved)
            request = observed[-1]["workspace_request"]
            self.assertIn("the independent evaluator owns scoring", request)
            if scalar_metric:
                self.assertIn("strict UTF-8 JSON array of finite numbers only", request)
                self.assertNotIn("training_sha256", observed[-1])
                self.assertNotIn("python_scalar_reference", observed[-1])
                self.assertIn("A development row has sample_id and features only", request)
                self.assertIn("A training row has sample_id, features (ordered numeric list), and target", request)
            else:
                self.assertNotIn("A development row has sample_id and features only", request)
            self.assertEqual(observed[-1]["required_workspace_paths"], ["main.py"])
            self.assertEqual(observed[-1]["approved_resource_requirements"],
                             [item.model_dump(include={"id", "category", "expectation"}) for item in grants])
            return result["objective_completeness"]["workspaces"][0]

        exact = study()
        self.assertEqual(exact["status"], "ready_for_admission_review")
        self.assertFalse(exact["independent_evaluation_measured"])
        self.assertFalse(exact["semantics_verified"])
        self.assertEqual(study(truncates=True)["status"], "ready_for_admission_review")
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
