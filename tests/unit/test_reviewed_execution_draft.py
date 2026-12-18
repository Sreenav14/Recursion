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

    def test_resource_revision_preserves_reviewed_experimental_lane(self):
        original = ResearchPlan(id=uuid4(), objective="Predict values and evaluate MAE.",
            domain="exploratory_research", requested_domain="auto", next_action="Review",
            state="plan_ready", plan_sha256="a"*64, inferred_python_draft=True,
            python_evaluation_draft=True, experiment_required=True, generate_workspace=True,
            require_objective_completeness=True, python_plan_review_required=True,
            objective_understanding=reviewed([("development_dataset", True), ("evaluation_data", True), ("runtime", True)]))
        catalog = Mock()
        catalog.read.return_value = original
        dataset = uuid4()
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), original.id,
            ResearchRevision(objective=original.objective, plan_sha256=original.plan_sha256,
                             dataset_version_id=dataset), "attach")
        body = catalog._save_plan.call_args.args[2]
        self.assertEqual(body.dataset_version_id, dataset)
        self.assertEqual(body.objective_understanding, original.objective_understanding)
        self.assertTrue(body.python_evaluation_draft)
        self.assertTrue(catalog._save_plan.call_args.kwargs["require_python_plan_review"])
        self.assertFalse(catalog._save_plan.call_args.kwargs["objective_changed"])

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
