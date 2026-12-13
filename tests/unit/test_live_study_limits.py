from unittest import TestCase

from research.kernel.research_contracts import ObjectiveModelBudget, ResearchWorkLimits
from research.persistence.research_runs import _live_study_limits


class LiveStudyLimitsTests(TestCase):
    def test_forecast_scales_only_with_admitted_followup_attempts(self):
        for rounds, calls, expected in (
            (0, None, 600), (1, None, 600), (2, None, 720), (3, None, 840),
            (3, 2, 600), (3, 11, 660), (2, 13, 720), (3, 10000, 840),
        ):
            with self.subTest(rounds=rounds, calls=calls):
                budget = ObjectiveModelBudget(max_iterations=rounds, max_calls=calls)
                limits = _live_study_limits(None, budget, restricted=False)
                self.assertEqual((limits.max_stages, limits.max_elapsed_seconds), (3, expected))
                self.assertEqual((budget.max_iterations, budget.max_calls), (rounds, calls))

    def test_pinned_and_restricted_limits_take_precedence(self):
        budget = ObjectiveModelBudget(max_iterations=3)
        for seconds in (30, 300, 900, 3600):
            saved = ResearchWorkLimits(max_stages=4, max_elapsed_seconds=seconds)
            for restricted in (False, True):
                self.assertIs(_live_study_limits(saved, budget, restricted=restricted), saved)
        self.assertEqual(_live_study_limits(None, budget, restricted=True),
                         ResearchWorkLimits(max_stages=3, max_elapsed_seconds=600))
