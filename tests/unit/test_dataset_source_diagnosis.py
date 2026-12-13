from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from research.evaluation.dataset_discovery import source_diagnosis
from research.kernel import Scope


def draft(objective, needs=None):
    return SimpleNamespace(
        objective=objective, python_evaluation_draft=True, development_dataset=None, superseded_by_id=None,
        objective_understanding=SimpleNamespace(interpretation=SimpleNamespace(needs=needs)),
    )


class SourceDiagnosisTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())

    def check(self, plan, code):
        actual, detail = source_diagnosis(plan, self.scope)
        self.assertEqual(actual, "DATASET_" + code)
        self.assertTrue(detail.strip())

    def test_plan_and_requirement_states(self):
        self.check(None, "PLAN_CHANGED")
        plan = draft("Compare forecasts", [])
        self.check(plan, "REQUIREMENTS_MISSING")
        plan.objective_review_pending = True
        self.check(plan, "REVIEW_PENDING")
        plan.development_dataset = object()
        self.check(plan, "ALREADY_ATTACHED")
        plan.superseded_by_id = uuid4()
        self.check(plan, "PLAN_CHANGED")

    def test_no_public_fallback_or_disclosure_for_project_names(self):
        plan = draft('Use project dataset "private-name"')
        self.check(plan, "NAME_UNRESOLVED")
        self.assertNotIn("private-name", source_diagnosis(plan, self.scope)[1])
        plan.constraints = ["dataset: Another"]
        self.check(plan, "NAME_AMBIGUOUS")

    def test_distinct_generation_restriction_and_unsupported_states(self):
        self.check(draft("Compare books using synthetic data"), "GENERATION_UNSUPPORTED")
        self.check(draft("Analyze local records offline"), "SOURCE_RESTRICTED")
        self.check(draft("Analyze book reviews"), "SOURCE_UNSUPPORTED")
        self.check(draft("Analyze books", [SimpleNamespace(resource="Reviewer", required=True,
                                                         purpose="Provide feedback")]), "REQUIREMENTS_MISSING")

    def test_permissions_are_scoped_and_selection_never_downloads(self):
        plan = draft("Build a movie recommender")
        with patch("research.evaluation.movie_ranking.fetch_bundle") as fetch:
            with patch.dict("os.environ", {"RECURSION_MOVIELENS_RESEARCH_WORKSPACE": str(uuid4())}):
                self.check(plan, "SOURCE_DISABLED")
            with patch.dict("os.environ", {"RECURSION_MOVIELENS_RESEARCH_WORKSPACE": str(self.scope.workspace_id)}):
                self.check(plan, "SOURCE_AVAILABLE")
            fetch.assert_not_called()
