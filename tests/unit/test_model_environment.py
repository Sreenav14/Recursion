from unittest import TestCase

from research.development.model_environment import selected_model_environment
from research.intelligence.model_runtime import automatic_python_model_pin, build_local_objective_runtime


class ModelEnvironmentTests(TestCase):
    def setUp(self):
        self.config = {
            "RECURSION_PLANNER_MODEL": "alpha/plan-v1",
            "RECURSION_RESEARCH_MODEL": "beta/analysis",
            "RECURSION_REASONING_MODEL": "beta/review",
            "RECURSION_REASONING_API_KEY": "dedicated",
            "ALPHA_API_KEY": "first",
            "BETA_API_KEY": "second",
            "UNUSED_API_KEY": "unused",
            "RECURSION_PLANNER_STRUCTURED_OUTPUT": "prompt",
        }

    def test_role_routes_propagate_only_selected_credentials(self):
        env = selected_model_environment(self.config)
        self.assertNotIn("UNUSED_API_KEY", env)
        runtime = build_local_objective_runtime(env)
        self.assertEqual([r.model for r in runtime.config.routes], ["alpha/plan-v1", "beta/analysis", "beta/review"])
        self.assertEqual(runtime.config.routes[-1].adapter.api_key_env, "RECURSION_REASONING_API_KEY")
        self.assertIsNone(automatic_python_model_pin(runtime))
        changed = build_local_objective_runtime(env | {"RECURSION_RESEARCH_MODEL": "beta/analysis-next"})
        self.assertNotEqual(automatic_python_model_pin(runtime, accept_metered_usage=True),
                            automatic_python_model_pin(changed, accept_metered_usage=True))

    def test_rejects_missing_auth_or_endpoint_overrides(self):
        for update in [{"ALPHA_API_KEY": ""}, {"RECURSION_PLANNER_MODEL": "invalid"},
                       {"RECURSION_RESEARCH_API_BASE": "https://unapproved.invalid"}]:
            with self.assertRaises(ValueError):
                selected_model_environment(self.config | update)
