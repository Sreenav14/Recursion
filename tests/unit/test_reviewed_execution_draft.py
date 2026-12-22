from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel.research_contracts import ResearchIntake, ResearchPlan, ResearchRevision, ReviewedObjective
from research.orchestration.objective_plan import reviewed_python_draft
from research.persistence.research_intake import PostgresResearchIntake


def reviewed(needs):
    return ReviewedObjective.model_validate({"interpretation": {
        "intent": "Fit and independently evaluate a numerical model.",
        "problem": "Predict numerical values.", "expected_outcomes": ["Verified comparison"],
        "deliverables": ["Report"], "success_criteria": ["Measure MAE"],
        "explicit_constraint_quotes": [], "inferred_constraints": [], "assumptions": [],
        "declared_constraints": [], "unspecified_information": [], "clarifying_questions": [],
        "needs": [{"kind": kind, "resource": kind, "purpose": "Support the objective", "required": required}
                  for kind, required in needs]}})


class ReviewedDraftTests(TestCase):
    def test_selected_comparator_never_overwrites_research_domain(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from research.kernel import Scope
        from research.evaluation.research_metrics import ResearchMetricSpec

        scope = Scope.parse(uuid4(), uuid4())
        dataset = uuid4()
        body = ResearchIntake(objective="Forecast monthly observations. Compare against the same month "
                                        "of the previous year. Minimize MAE.",
                              domain="greenfield_engineering", dataset_version_id=dataset,
                              objective_understanding=reviewed([]), generate_workspace=True,
                              python_evaluation_draft=True, require_objective_completeness=True,
                              experiment_required=True)
        cursor = Mock()
        cursor.fetchone.return_value = (uuid4(), dataset, "Observations", "a"*64)
        catalog = PostgresResearchIntake(Mock())
        catalog._project = Mock(return_value=nullcontext((cursor, uuid4())))
        catalog._replay_plan = Mock(side_effect=[None, True])
        with (
            patch("research.persistence.python_evaluation_packages.infer_plan_development_metric",
                  return_value=(ResearchMetricSpec("mae"), None)),
            patch("research.persistence.research_intake._trusted_generated_reference", return_value=None) as choose,
        ):
            catalog._save_plan(scope, Mock(), body, "test")
        self.assertEqual(choose.call_args.kwargs["method"], "seasonal-lag-v1")
        saved = ResearchPlan.model_validate_json(cursor.execute.call_args.args[1][-1])
        self.assertEqual(saved.domain, body.domain)

    def test_infer_only_supported_reviewed_capabilities(self):
        needs = [("development_dataset", True), ("evaluation_data", True), ("runtime", True)]
        body = ResearchIntake(objective="Predict continuous values and evaluate MAE.",
                              objective_understanding=reviewed(needs))
        self.assertTrue(reviewed_python_draft(body))
        for changes in (
            {"objective_understanding": reviewed([])},
            {"objective_understanding": reviewed(needs[:-1])},
            {"objective_understanding": reviewed(needs[:-1] + [("runtime", False)])},
            {"objective": "Evaluate classification F1."},
            {"constraints": ["Do not run experiments."]},
            {"domain": "architecture_comparison"},
            {"generate_workspace": True},
            {"objective_understanding": None},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(reviewed_python_draft(body.model_copy(update=changes)))

    def test_a_model_runtime_need_cannot_override_explicit_method_or_runtime(self):
        needed = [("development_dataset", True), ("evaluation_data", True)]
        for objective in (
            "Predict continuous values and evaluate MAE. Use Julia.",
            "Predict continuous values and evaluate MAE. Requires Julia.",
            "Predict continuous values and evaluate MAE. Runtime: R.",
            "Predict continuous values and evaluate MAE. Runtime:Julia.",
            "Train a regression model in R. Score with MAE.",
            "Predict continuous values and evaluate MAE. Without Python.",
            "Compare MAE for forecasting methods. Use published reported results.",
            "Compare predictors by MAE. Literature-only comparison.",
        ):
            for runtime in ([], [("runtime", True)]):
                with self.subTest(objective=objective, runtime=runtime):
                    self.assertFalse(reviewed_python_draft(ResearchIntake(
                        objective=objective, objective_understanding=reviewed(needed + runtime))))
        review = reviewed(needed + [("runtime", True)])
        choice = ReviewedObjective.model_validate(review.model_dump(mode="json") | {"clarification_answers": [
            {"question": "Which runtime?", "answer": "Use Julia."}
        ]})
        body = ResearchIntake(objective="Predict continuous values and evaluate MAE.", objective_understanding=choice)
        self.assertFalse(reviewed_python_draft(body))
        self.assertTrue(reviewed_python_draft(body.model_copy(update={
            "objective_understanding": review, "constraints": ["Do not use Julia. Use Python standard library."],
        })))

    def test_explicit_python_intake_rejects_new_conflicts_but_replays_exact_historical_plan(self):
        from contextlib import nullcontext
        from research.kernel import Problem, Scope
        from research.orchestration.objective_plan import python_scope_conflicts

        store = PostgresResearchIntake(Mock())
        cursor = Mock()
        cursor.fetchone.return_value = None
        scope = Scope.parse(uuid4(), uuid4())
        who, actor = Mock(), uuid4()
        store._project = Mock(side_effect=lambda *_args, **_kwargs: nullcontext((cursor, actor)))
        store._replay_plan = Mock(wraps=store._replay_plan)
        nominal = ResearchIntake(
            objective="Predict continuous values and evaluate MAE.", python_evaluation_draft=True,
            generate_workspace=True, require_objective_completeness=True, experiment_required=True,
        )
        for constraint in ("Without Python.", "Requires Julia.", "Runtime: R.", "Do not write code.",
                           "Use published reported results."):
            with self.subTest(constraint=constraint):
                body = nominal.model_copy(update={"constraints": [constraint]})
                with self.assertRaises(Problem) as caught:
                    store._save_plan(scope, who, body, "conflicting-scope")
                self.assertEqual(caught.exception.code, "PYTHON_EVALUATION_DRAFT_CONFLICT")
                self.assertEqual(caught.exception.status, 422)
        # Use the real replay implementation and its exact request identity.
        _, identity, request_sha, _ = store._replay_plan.call_args.args
        historical = ResearchPlan(
            id=identity[-1], objective=body.objective, constraints=body.constraints,
            domain="exploratory_research", next_action="Review", state="plan_ready",
            plan_sha256="a" * 64, python_evaluation_draft=True, generate_workspace=True,
            require_objective_completeness=True, experiment_required=True,
        )
        cursor.fetchone.return_value = (request_sha, historical.model_dump(mode="json"))
        self.assertEqual(store._save_plan(scope, who, body, "conflicting-scope"), historical)
        with self.assertRaises(Problem) as changed:
            store._save_plan(scope, who, body.model_copy(update={"constraints": ["Different scope."]}),
                             "conflicting-scope")
        self.assertEqual(changed.exception.code, "IDEMPOTENCY_MISMATCH")
        self.assertTrue(all("SELECT request_sha256, plan" in call.args[0]
                            for call in cursor.execute.call_args_list))
        for allowed in ("Do not use Julia. Runtime: Python.", "Use NumPy. No Python package installations.",
                        "Use Python. Do not use any external datasets."):
            self.assertFalse(python_scope_conflicts(nominal.model_copy(update={"constraints": [allowed]})))

    def test_inferred_draft_does_not_survive_changed_objective(self):
        original = ResearchPlan(id=uuid4(), objective="Predict continuous values and evaluate MAE.",
            domain="exploratory_research", requested_domain="auto", next_action="Review",
            state="plan_ready", plan_sha256="a"*64, inferred_python_draft=True,
            python_evaluation_draft=True, experiment_required=True, generate_workspace=True,
            require_objective_completeness=True, python_plan_review_required=True,
            objective_understanding=reviewed([("development_dataset", True), ("evaluation_data", True), ("runtime", True)]))
        catalog = Mock()
        catalog.read.return_value = original
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id,
            ResearchRevision(objective="Compare recovery methods without writing code.",
                             plan_sha256=original.plan_sha256), "revise")
        body = catalog._save_plan.call_args.args[2]
        self.assertIsNone(body.objective_understanding)
        self.assertFalse(body.python_evaluation_draft)
        self.assertFalse(body.experiment_required)
        self.assertFalse(body.generate_workspace)
        self.assertFalse(body.require_objective_completeness)
        self.assertFalse(catalog._save_plan.call_args.kwargs["require_python_plan_review"])

    def test_remove_last_saved_document_only_from_pending_successor(self):
        from research.kernel import Problem

        source = uuid4()
        original = ResearchPlan(id=uuid4(), objective="Compare recovery methods.",
            domain="auto", next_action="Interpret", state="needs_input",
            plan_sha256="a" * 64, objective_review_pending=True, source_version_ids=[source])
        catalog = Mock()
        catalog.read.return_value = original
        fields = dict(objective=original.objective, plan_sha256=original.plan_sha256)
        revision = ResearchRevision(**fields, source_version_ids=[])
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id, revision, "detach")
        body = catalog._save_plan.call_args.args[2]
        self.assertEqual(body.source_version_ids, [])
        self.assertEqual(original.source_version_ids, [source])
        self.assertEqual(body.objective, original.objective)
        self.assertIsNone(body.budget_authorization)
        self.assertTrue(catalog._save_plan.call_args.kwargs["removing_draft_documents"])
        with self.assertRaises(Problem):
            PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id,
                ResearchRevision(**fields, source_version_ids=[uuid4()]), "foreign-doc")
        catalog.read.return_value = original.model_copy(update={"objective_review_pending": False})
        with self.assertRaises(Problem):
            PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id, revision, "not-pending")

    def test_clearing_explicit_pending_python_preserves_guidance_and_drops_execution_scope(self):
        from research.kernel import Problem

        source = uuid4()
        original = ResearchPlan(id=uuid4(), objective="Compare recovery methods without running code.",
            domain="auto", requested_domain="greenfield_engineering", next_action="Interpret", state="needs_input",
            plan_sha256="a" * 64, objective_review_pending=True, python_evaluation_draft=True,
            experiment_required=True, generate_workspace=True, require_objective_completeness=True,
            python_plan_review_required=True, constraints=["Preserve the evidence."],
            source_version_ids=[source], external_references=["Retained design note"])
        catalog = Mock()
        catalog.read.return_value = original
        fields = dict(objective=original.objective, plan_sha256=original.plan_sha256,
                      clear_python_evaluation=True, constraints=["Do not collect new data."])
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id, ResearchRevision(**fields), "clear")
        result = catalog._save_plan.call_args.args[2]
        self.assertEqual(result.objective, original.objective)
        self.assertEqual(result.constraints, ["Preserve the evidence.", "Do not collect new data."])
        self.assertEqual(result.source_version_ids, [source])
        self.assertEqual(result.external_references, original.external_references)
        self.assertEqual(result.domain, "auto")
        for field in ("objective_understanding", "budget_authorization", "dataset_version_id", "reference_baseline_artifact_id",
                      "python_execution_resources", "python_evaluation_draft", "experiment_required", "generate_workspace",
                      "require_objective_completeness", "restricted_contract_id"):
            self.assertFalse(getattr(result, field), field)
        options = catalog._save_plan.call_args.kwargs
        self.assertIs(options["previous"], original)
        self.assertTrue(options["clear_python_evaluation"] and options["objective_changed"])
        self.assertFalse(options["require_python_plan_review"])
        catalog._save_plan.reset_mock()
        for invalid, updates in ((original, {"dataset_version_id": uuid4()}),
                                 (original, {"generate_workspace": True}),
                                 (original.model_copy(update={"objective_review_pending": False}), {}),
                                 (original.model_copy(update={"inferred_python_draft": True}), {})):
            catalog.read.return_value = invalid
            with self.assertRaises(Problem) as denied:
                PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id,
                    ResearchRevision(**(fields | updates)), "clear")
            self.assertEqual(denied.exception.code, "PYTHON_EVALUATION_CLEAR_INVALID")
        catalog._save_plan.assert_not_called()

    def test_clear_request_fingerprint_distinguishes_reset_and_replays_before_current_plan_checks(self):
        from contextlib import nullcontext
        from research.kernel import Problem, Scope

        scope, actor, cursor = Scope.parse(uuid4(), uuid4()), uuid4(), Mock()
        old = ResearchPlan(id=uuid4(), objective="Compare recovery methods.", domain="auto",
            next_action="Interpret", state="needs_input", plan_sha256="a" * 64,
            objective_review_pending=True, python_evaluation_draft=True)
        saved = old.model_copy(update={"id": uuid4(), "python_evaluation_draft": False, "revision": 2,
                                       "supersedes_plan_id": old.id, "plan_sha256": "b" * 64})
        body = ResearchIntake(objective=old.objective)
        store = PostgresResearchIntake(Mock())
        store._project = Mock(return_value=nullcontext((cursor, actor)))
        store._replay_plan = Mock(return_value=saved)
        store._check_revision = Mock()
        cursor.fetchone.return_value = ("owner",)
        base = {"previous": old, "objective_changed": True}
        for option in ({}, {"clear_python_evaluation": False}, {"clear_python_evaluation": True},
                       {"clear_python_evaluation": True}):
            self.assertIs(store._save_plan(scope, Mock(), body, "same-key", **(base | option)), saved)
        keys = [call.args[1] for call in store._replay_plan.call_args_list]
        shas = [call.args[2] for call in store._replay_plan.call_args_list]
        self.assertEqual(len(set(keys)), 1)
        self.assertEqual(shas[0], shas[1])
        self.assertEqual(shas[2], shas[3])
        self.assertNotEqual(shas[0], shas[2])
        store._check_revision.assert_not_called()
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertTrue(all("SELECT role" in query.args[0] for query in cursor.execute.call_args_list))
        store._replay_plan.reset_mock()
        cursor.fetchone.return_value = ("developer",)
        with self.assertRaises(Problem) as denied:
            store._save_plan(scope, Mock(), body, "same-key", **(base | {"clear_python_evaluation": True}))
        self.assertEqual((denied.exception.status, denied.exception.code), (403, "PYTHON_EVALUATION_CLEAR_OWNER_REQUIRED"))
        store._replay_plan.assert_not_called()

    def test_clear_pending_python_rechecks_exact_evaluator_and_automatic_start_authority(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from research.kernel import Problem, Scope

        scope, cursor = Scope.parse(uuid4(), uuid4()), Mock()
        old = SimpleNamespace(id=uuid4(), plan_sha256="a" * 64)
        with patch("research.persistence.python_plan_review.read_review") as review, \
             patch("research.persistence.python_plan_review.read_authorization") as consent:
            for status, activation in (("approved", None), ("approval_stale", "revoked"), ("pending", None),
                                       ("declined", None), (None, "authorized"), (None, "started"), (None, "unknown"),
                                       ("pending", "revoked"), (None, "revoked"), (None, "expired"), (None, None)):
                with self.subTest(status=status, activation=activation):
                    review.return_value = SimpleNamespace(status=status) if status else None
                    consent.return_value = (None, None, None, activation) if activation else None
                    if status is not None or activation not in (None, "revoked", "expired"):
                        with self.assertRaises(Problem) as denied:
                            PostgresResearchIntake._check_python_clear_authority(cursor, scope, old)
                        self.assertEqual(denied.exception.code, "PYTHON_EVALUATION_CLEAR_AUTHORITY_EXISTS")
                    else:
                        PostgresResearchIntake._check_python_clear_authority(cursor, scope, old)
                    exact = (cursor, (scope.workspace_id, scope.project_id, old.id), old.plan_sha256)
                    self.assertEqual(review.call_args.args, exact)
                    self.assertEqual(consent.call_args.args, exact)

    def test_resource_revision_preserves_reviewed_experimental_lane(self):
        original = ResearchPlan(id=uuid4(), objective="Predict values and evaluate MAE.",
            domain="exploratory_research", requested_domain="auto", next_action="Review",
            state="plan_ready", plan_sha256="a"*64, inferred_python_draft=True,
            python_evaluation_draft=True, experiment_required=True, generate_workspace=True,
            require_objective_completeness=True, python_plan_review_required=True,
            objective_understanding=reviewed([("development_dataset", True), ("evaluation_data", True), ("runtime", True)]))
        catalog = Mock()
        catalog.read.return_value = original
        dataset, ridge_reference = uuid4(), uuid4()
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id,
            ResearchRevision(objective=original.objective, plan_sha256=original.plan_sha256,
                             dataset_version_id=dataset, reference_baseline_artifact_id=ridge_reference), "attach")
        body = catalog._save_plan.call_args.args[2]
        self.assertEqual(body.dataset_version_id, dataset)
        self.assertEqual(body.reference_baseline_artifact_id, ridge_reference)
        self.assertEqual(body.objective_understanding, original.objective_understanding)
        self.assertTrue(body.python_evaluation_draft)
        self.assertTrue(catalog._save_plan.call_args.kwargs["require_python_plan_review"])
        self.assertFalse(catalog._save_plan.call_args.kwargs["objective_changed"])

    def test_resource_revision_rejects_inputs_outside_current_project(self):
        from contextlib import nullcontext
        from research.kernel import Problem, Scope

        scope = Scope.parse(uuid4(), uuid4())
        dataset_id, reference_id, actor = uuid4(), uuid4(), uuid4()
        body = ResearchIntake(
            objective="Fit a regression model and compare independent MAE on CPU.",
            domain="greenfield_engineering", dataset_version_id=dataset_id,
            reference_baseline_artifact_id=reference_id, python_evaluation_draft=True,
            generate_workspace=True, require_objective_completeness=True,
            experiment_required=True, objective_understanding=reviewed([]),
        )
        original = ResearchPlan(
            id=uuid4(), objective=body.objective, domain=body.domain, state="plan_ready",
            next_action="Review", plan_sha256="a" * 64,
        )
        dataset = (uuid4(), dataset_id, "Prepared development data", "b" * 64)
        for rows, code, resource in (
            ([None], "DATASET_VERSION_NOT_AVAILABLE", dataset_id),
            ([dataset, None], "REFERENCE_BASELINE_UNAVAILABLE", reference_id),
        ):
            with self.subTest(code=code):
                cursor = Mock()
                cursor.fetchone.side_effect = rows
                catalog = PostgresResearchIntake(Mock())
                catalog._project = Mock(return_value=nullcontext((cursor, actor)))
                catalog._replay_plan = Mock(return_value=None)
                catalog._check_revision = Mock()
                with self.assertRaises(Problem) as denied:
                    catalog._save_plan(scope, Mock(), body, "attach", previous=original,
                                       require_python_plan_review=True)
                self.assertEqual(denied.exception.code, code)
                self.assertEqual(cursor.execute.call_args.args[1],
                                 (scope.workspace_id, scope.project_id, resource))
                self.assertTrue(all("INSERT" not in call.args[0] and "UPDATE" not in call.args[0]
                                    for call in cursor.execute.call_args_list))


    def test_reviewed_cpu_comparison_can_propose_draft_without_runtime_need(self):
        needs = [(kind, True) for kind in ("development_dataset", "evaluation_data", "baseline", "public_reference", "literature")]
        review = reviewed(needs)
        review = review.model_copy(update={"interpretation": review.interpretation.model_copy(
            update={"expected_outcomes": ["Measured candidate and baseline MAE"]})})
        body = ResearchIntake(objective="Fit candidates and compare MAE with a training-only baseline on CPU.",
                              objective_understanding=review)
        self.assertTrue(reviewed_python_draft(body))
        for constraint in ("Literature-only comparison", "Use Julia", "Use PyTorch",
                           "Do not execute experiments.", "Use published reported results"):
            with self.subTest(constraint=constraint):
                self.assertFalse(reviewed_python_draft(body.model_copy(update={"constraints": [constraint]})))
        for needs_update in (needs[:2], needs + [("dependency", True)]):
            with self.subTest(needs=needs_update):
                self.assertFalse(reviewed_python_draft(body.model_copy(update={
                    "objective_understanding": reviewed(needs_update)})))
        self.assertFalse(reviewed_python_draft(
            body.model_copy(update={"objective": "Fit candidates and compare MAE with a training-only baseline."})))

    def test_does_not_drop_explicit_python_experiment_when_advisory_needs_are_incomplete(self):
        from research.orchestration.resource_routing import plan_requirements

        review = reviewed([("development_dataset", True), ("evaluation_data", True)])
        text = ("Build and experimentally evaluate a regression model for a numeric target. "
                "Use CPU and Python standard library only. Score with MAE.")
        body = ResearchIntake(objective=text, objective_understanding=review)
        self.assertTrue(reviewed_python_draft(body))
        pending = plan_requirements(review, objective=text, python_draft=True)
        self.assertTrue(all(row["status"] == "pending" for row in pending))
        self.assertEqual({row["kind"] for row in pending},
                         {"development_dataset", "evaluation_data", "runtime", "baseline", "metric"})
        for extra in ("Do not use Python.", "Do not run experiments.", "Use Julia.",
                      "Use PyTorch.", "Use published reported results only."):
            self.assertFalse(reviewed_python_draft(body.model_copy(update={"constraints": [extra]})))
        for objective in (text.replace("Build and experimentally evaluate", "Review"),
                          text.replace("Use CPU and Python standard library only.", "Prefer CPU."),
                          text.replace("Score with MAE.", "Score with F1.")):
            self.assertFalse(reviewed_python_draft(body.model_copy(update={"objective": objective})))
        self.assertFalse(reviewed_python_draft(body.model_copy(update={
            "objective_understanding": reviewed([("development_dataset", True), ("evaluation_data", True),
                                                ("dependency", True)])})))

    def test_existing_resource_confirmation_is_not_an_experiment_prohibition(self):
        review = reviewed([(kind, True) for kind in
                           ("development_dataset", "evaluation_data", "baseline", "runtime", "metric")])
        body = ResearchIntake(objective="Predict numerical values on CPU and measure independent MAE.",
                              objective_understanding=review)
        def confirmed(answer):
            data = review.model_dump(mode="json")
            data["clarification_answers"] = [{"question": "Which split and baseline?",
                                             "answer": answer}]
            return body.model_copy(update={"objective_understanding": ReviewedObjective.model_validate(data)})
        confirmation = ("Use the approved Python runtime; no new split, runtime, metric or baseline decision is needed. "
                        "Do not tune the baseline from development results. Do not access the final holdout. "
                        "No other experimental or literature-selection decision needs clarification.")
        self.assertTrue(reviewed_python_draft(confirmed(confirmation)))
        for text in ("Do not run experiments", "No runtime", "Do not write code",
                     "Without writing code", "Avoid running an experiment", "Do not use any datasets",
                     "No new experiments", "Do not write or execute code"):
            with self.subTest(text=text):
                self.assertFalse(reviewed_python_draft(confirmed(confirmation + " " + text + ".")))
