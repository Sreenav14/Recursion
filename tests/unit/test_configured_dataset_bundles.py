import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from research.evaluation.dataset_discovery import (
    ConfiguredDevelopmentBundle, configured_sources, public_development_source, registered_source, source_allowed,
)


class ConfiguredDatasetTests(TestCase):
    url = "https://data.example.org/observations.json"
    name = "Materials response observations"
    digest = "a" * 64

    def config(self, rows=None, hosts="data.example.org"):
        return patch.dict("os.environ", {"RECURSION_PUBLIC_DATASET_BUNDLES": json.dumps(
            rows if rows is not None else [{"url": self.url, "name": self.name, "sha256": self.digest}]),
            "RECURSION_DATASET_PUBLIC_HOSTS": hosts})

    def plan(self, objective="Predict response and measure MAE.", constraints=(), name=None):
        return SimpleNamespace(objective=objective, constraints=constraints, external_references=[],
            python_evaluation_draft=True, development_dataset=None, superseded_by_id=None,
            objective_review_pending=False, objective_understanding=SimpleNamespace(
                clarification_answers=[], interpretation=SimpleNamespace(
                    needs=[SimpleNamespace(kind="development_dataset", required=True,
                        resource=name or self.name, purpose="Fit and evaluate numerical responses.")],
                    declared_constraints=[], explicit_constraint_quotes=[])))

    def test_configured_source_selected_without_domain_adapter(self):
        scope = SimpleNamespace(workspace_id=uuid4())
        with self.config():
            source = public_development_source(self.plan())
            self.assertIsInstance(source, ConfiguredDevelopmentBundle)
            self.assertEqual(source, registered_source(self.url))
            self.assertTrue(source_allowed(source, scope))
            with patch("research.knowledge.public_references.fetch_public_dataset_bundle", return_value=b"bundle") as fetch:
                self.assertEqual(source.fetch_bundle(), b"bundle")
                fetch.assert_called_once_with(self.url, frozenset({"data.example.org"}),
                                              expected_sha256=self.digest, return_content=True)
            with self.config(hosts="other.example.org"):
                self.assertFalse(source_allowed(source, scope))

    def test_explicit_url_and_constraints_do_not_fall_through(self):
        with self.config():
            self.assertEqual(public_development_source(self.plan("Dataset: " + self.url)).SOURCE, self.url)
            self.assertIsNone(public_development_source(self.plan("Dataset: https://other.example.org/new.json")))
            self.assertIsNone(public_development_source(self.plan(constraints=["Work offline."])))
            self.assertIsNone(public_development_source(self.plan(name="Different materials data")))

    def test_invalid_and_ambiguous_configuration_fails_closed(self):
        base = {"url": self.url, "name": self.name, "sha256": self.digest}
        for rows in ([base, base], [base | {"sha256": "unknown"}],
                     [base | {"url": "http://data.example.org/observations.json"}],
                     [base | {"url": self.url + "?token=bad"}]):
            with self.subTest(rows=rows), self.config(rows):
                self.assertEqual(configured_sources(), ())
                self.assertIsNone(registered_source(self.url))
