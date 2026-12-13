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

    def test_configured_raw_table_uses_existing_private_import_boundary(self):
        from hashlib import sha256
        from research.evaluation.dataset_discovery import ConfiguredTabularDataset
        from research.evaluation.development_inputs import prepare_development_inputs

        raw = b"temperature,response,partition\n10,11,training\n20,22,training\n30,33,development\n"
        row = {"url": self.url, "name": self.name, "sha256": sha256(raw).hexdigest(),
               "tabular": {"license": "CC BY 4.0", "delimiter": ",", "feature_columns": ["temperature"],
                           "target_column": "response", "partition_column": "partition"}}
        with self.config([row]):
            source = registered_source(self.url)
            self.assertIsInstance(source, ConfiguredTabularDataset)
            with patch("research.knowledge.public_references.fetch_public_tabular_source", return_value=raw):
                bundle = source.fetch_bundle()
            result = prepare_development_inputs(bundle, source_sha256=sha256(bundle).hexdigest())
            self.assertEqual(json.loads(result.source_declaration)["source_sha256"], row["sha256"])
            self.assertEqual(json.loads(result.source_declaration)["origin"], "public_web")
            self.assertEqual(json.loads(result.features)["development"], [
                {"sample_id": "row-2", "features": [30.0]}])
            self.assertEqual(json.loads(result.development_cases), [{"sample_id": "row-2", "target": 33.0}])
            with patch("research.knowledge.public_references.fetch_public_tabular_source", return_value=raw + b"x"):
                with self.assertRaises(ValueError):
                    source.fetch_bundle()
        with self.config([row | {"tabular": row["tabular"] | {"license": "CC0"}}]):
            self.assertNotEqual(registered_source(self.url).REVISION, source.REVISION)
        with self.config([row | {"tabular": row["tabular"] | {"feature_columns": ["response"]}}]):
            self.assertIsNone(registered_source(self.url))

    def test_public_json_and_jsonl_use_same_partition_contract(self):
        from hashlib import sha256
        from research.evaluation.development_inputs import prepare_development_inputs

        records = [
            {"temperature": 10, "response": 11, "partition": "training"},
            {"temperature": 20, "response": 22, "partition": "training"},
            {"temperature": 30, "response": 33, "partition": "development"},
        ]
        for encoding in ("json", "ndjson"):
            raw = (json.dumps(records) if encoding == "json" else
                   "\n".join(json.dumps(record) for record in records)).encode()
            row = {"url": self.url, "name": self.name, "sha256": sha256(raw).hexdigest(),
                   "tabular": {"license": "CC BY 4.0", "format": encoding,
                               "feature_columns": ["temperature"], "target_column": "response",
                               "partition_column": "partition"}}
            with self.subTest(encoding=encoding), self.config([row]):
                source = registered_source(self.url)
                self.assertEqual(source.format, encoding)
                with patch("research.knowledge.public_references.fetch_public_tabular_source", return_value=raw):
                    bundle = source.fetch_bundle()
                result = prepare_development_inputs(bundle, source_sha256=sha256(bundle).hexdigest())
                self.assertEqual(json.loads(result.features)["development"],
                                 [{"sample_id": "row-2", "features": [30.0]}])
                self.assertEqual(json.loads(result.development_cases),
                                 [{"sample_id": "row-2", "target": 33.0}])
                self.assertEqual(json.loads(result.source_declaration)["source_sha256"], row["sha256"])

    def test_auto_encoding_uses_declared_columns_and_rejects_unknown_formats(self):
        from research.evaluation.development_inputs import detect_tabular_encoding
        columns = ("temperature", "response", "partition")
        for delimiter in (",", "\t", ";", " "):
            raw = delimiter.join(columns) + "\n1" + delimiter + "2" + delimiter + "training"
            self.assertEqual(detect_tabular_encoding(raw, columns),
                             {"csv": raw, "delimiter": delimiter})
        for raw, format in (('[{"temperature":1}]', "json"), ('{"temperature":1}\n{"temperature":2}', "ndjson")):
            self.assertEqual(detect_tabular_encoding(raw, columns), {"records": raw, "format": format})
        for raw in ("unrecognized file format", "temperature,response,unrelated"):
            with self.assertRaises(ValueError):
                detect_tabular_encoding(raw, columns)

    def test_invalid_and_ambiguous_configuration_fails_closed(self):
        base = {"url": self.url, "name": self.name, "sha256": self.digest}
        for rows in ([base, base], [base | {"sha256": "unknown"}],
                     [base | {"url": "http://data.example.org/observations.json"}],
                     [base | {"url": self.url + "?token=bad"}]):
            with self.subTest(rows=rows), self.config(rows):
                self.assertEqual(configured_sources(), ())
                self.assertIsNone(registered_source(self.url))
