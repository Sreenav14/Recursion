"""Probe only the opt-in scope guard, without provider or database calls."""

import unittest
from unittest.mock import patch

from research.api.settings import local_objective_models_enabled


class RehearsalLocalObjectiveScopeTests(unittest.TestCase):
    opt_in = {
        "RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": "1",
        "RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS": "1",
        "RECURSION_REHEARSAL_POSTGRES_PORT": "61863",
        "RECURSION_REHEARSAL_WORKSPACE_ID": "91cce7eb-ed65-41c3-a476-c4cdc7396ce3",
        "RECURSION_ENVIRONMENT": "development",
    }
    clone = "host=127.0.0.1 port=61863 dbname=recursion_rehearsal_071_087 user=lab"
    original = "host=127.0.0.1 port=15432 dbname=recursion user=dev"

    @patch("research.api.settings.Path.exists", return_value=False)
    def test_requires_both_flags_preserving_original_mode(self, _):
        original_env = {"RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": "1", "RECURSION_ENVIRONMENT": "development"}
        self.assertTrue(local_objective_models_enabled(original_env, self.original))
        self.assertTrue(local_objective_models_enabled(self.opt_in, self.clone))
        self.assertFalse(local_objective_models_enabled(
            self.opt_in | {"RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": "0"}, self.clone))
        with self.assertRaises(ValueError):
            local_objective_models_enabled(original_env, self.clone)
        with self.assertRaises(ValueError):
            local_objective_models_enabled(self.opt_in, self.original)

    @patch("research.api.settings.Path.exists", return_value=False)
    def test_mismatched_database_routing_or_scope_fails_closed(self, _):
        for dsn in (
            self.clone.replace("127.0.0.1", "localhost"),
            self.clone.replace("127.0.0.1", "127.0.0.1,example.com"),
            self.clone.replace("61863", "61864"),
            self.clone + " hostaddr=203.0.113.10",
            self.clone + " service=outside",
            self.clone.replace("recursion_rehearsal_071_087", "other_copy"),
        ):
            with self.subTest(dsn=dsn), self.assertRaises(ValueError):
                local_objective_models_enabled(self.opt_in, dsn)
        for patch_env in (
            {"RECURSION_REHEARSAL_WORKSPACE_ID": ""},
            {"RECURSION_REHEARSAL_WORKSPACE_ID": "00000000-0000-0000-0000-000000000000"},
            {"RECURSION_REHEARSAL_POSTGRES_PORT": ""},
            {"RECURSION_REHEARSAL_POSTGRES_PORT": "abcde"},
            {"RECURSION_ENVIRONMENT": "test"},
            {"RECURSION_CONTAINER": "1"},
            {"RECURSION_API_HOST": "0.0.0.0"},
            {"PGHOSTADDR": "203.0.113.10"},
            {"PGSERVICE": "outside"},
        ):
            with self.subTest(patch_env=patch_env), self.assertRaises(ValueError):
                local_objective_models_enabled(self.opt_in | patch_env, self.clone)
        for disallowed_port in ("15432", "25432", "65536"):
            with self.subTest(disallowed_port=disallowed_port), self.assertRaises(ValueError):
                local_objective_models_enabled(
                    self.opt_in | {"RECURSION_REHEARSAL_POSTGRES_PORT": disallowed_port},
                    self.clone.replace("61863", disallowed_port),
                )

    @patch("research.api.settings.Path.exists", return_value=True)
    def test_container_host_is_not_eligible(self, _):
        with self.assertRaises(ValueError):
            local_objective_models_enabled(self.opt_in, self.clone)
