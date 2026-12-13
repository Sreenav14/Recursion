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
