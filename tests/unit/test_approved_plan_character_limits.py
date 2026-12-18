from unittest import TestCase

from pydantic import ValidationError

from research.orchestration.objective_research import WorkspaceDesign, _approved_plan_character_limits


class ApprovedPlanCharacterLimitTests(TestCase):
    def test_hints_match_compact_planner_string_limits(self):
        self.assertEqual(_approved_plan_character_limits(), {
            "questions[]": 240, "success_criteria[]": 240, "methodology": 1200,
            "design.source_path": 160, "design.function": 240,
            "design.algorithm": 240, "design.deliverable": 240,
        })

    def test_design_validator_still_rejects_one_character_over_limit(self):
        maximum = _approved_plan_character_limits()["design.algorithm"]
        fields = dict(source_path="solution.py", function="Predict", deliverable="Candidate")
        self.assertEqual(len(WorkspaceDesign(**fields, algorithm="x" * maximum).algorithm), maximum)
        with self.assertRaises(ValidationError):
            WorkspaceDesign(**fields, algorithm="x" * (maximum + 1))
