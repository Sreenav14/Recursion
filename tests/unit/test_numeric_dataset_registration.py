"""No case leaks, no unverified import, and exact idempotent replay."""
from dataclasses import replace
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from research.evaluation.forecast_intake import prepare_monthly_forecast
from research.evaluation.development_inputs import prepare_development_inputs
from research.evaluation.numeric_dataset_registration import ScopedDevelopmentPublisher, development_registration, register_development_dataset
from research.evaluation.private_import import InvalidBenchmarkImport
from research.kernel import Scope


class NumericRegistrationTests(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.dataset, self.version = uuid4(), uuid4()
        rows = [{"month": f"2020-{n:02}", "value": n} for n in range(1, 13)]
        rows.append({"month": "2021-01", "value": 990001})
        source = json.dumps(rows).encode()
        forecast = prepare_monthly_forecast(
            source, source_sha256=sha256(source).hexdigest(), first_training_month="2020-01",
            forecast_origin="2020-12", last_development_month="2021-01", metric="mae",
        )
        self.prepared = self.bundle(json.loads(forecast.features), json.loads(forecast.development_cases),
                                    {"series": "one fixed-origin forecast"})
        self.args = (self.scope, self.dataset, self.version, self.prepared)
        self.versions = {"feature_version": "features-1", "case_version": "cases-1"}

    @staticmethod
    def bundle(features, cases, schema):
        data = json.dumps({
            "source": {"origin": "synthetic", "reference": "deterministic fixture", "license": "CC0-1.0",
                       "source_sha256": "a" * 64},
            "feature_schema": schema, "features": features, "development_cases": cases,
        }).encode()
        return prepare_development_inputs(data, source_sha256=sha256(data).hexdigest())

    def test_ranking_inputs_use_the_same_registry_and_public_evaluator_contract(self):
        ranking = self.bundle([{"query": "recommend examples", "items": ["first", "second"]}],
                              [{"sample_id": "query-1", "candidate_ids": ["first", "second"],
                                "target": {"second": 2}}], {"items": "ordered candidate IDs"})
        pins = development_registration(*self.args[:3], ranking, **self.versions)
        forecast = development_registration(*self.args, **self.versions)
        self.assertEqual(forecast.split_id, pins.split_id)
        self.assertNotEqual(forecast.manifest_sha256, pins.manifest_sha256)
        self.assertNotEqual(forecast.handle.schema_sha256, pins.handle.schema_sha256)
        self.assertNotIn(b"target", ranking.features)
        self.assertIn(b'"target":{"second":2}', ranking.development_cases)

    def test_declared_scalar_baseline_inputs_pin_training_and_order_without_leaking_cases(self):
        from research.evaluation.scalar_reference_proposal import scalar_reference_feature_schema
        from research.kernel import fingerprint

        train = [{"sample_id":"train-01", "features":[1, 2], "target":5},
                 {"sample_id":"train-02", "features":[3, 4], "target":9}]
        dev = [{"sample_id":"dev-01", "features":[5, 6]},
               {"sample_id":"dev-02", "features":[7, 8]}]
        rows = {"training":train, "development":dev}
        cases = [{"sample_id":"dev-01", "target":99001}, {"sample_id":"dev-02", "target":99002}]
        schema = scalar_reference_feature_schema(fingerprint(train))
        sealed = self.bundle(rows, cases, schema)
        altered = self.bundle(rows, [case | {"target": -case["target"]} for case in cases], schema)
        self.assertEqual(sealed.features_sha256, altered.features_sha256)
        self.assertEqual(sealed.schema_sha256, altered.schema_sha256)
        self.assertNotEqual(sealed.cases_sha256, altered.cases_sha256)
        self.assertNotIn(b"99001", sealed.features)
        with self.assertRaisesRegex(ValueError, "in order"):
            self.bundle(rows, list(reversed(cases)), schema)
        with self.assertRaises(ValueError):
            self.bundle(rows | {"development": [dev[0] | {"target": 1}, dev[1]]}, cases, schema)


    def test_rejects_duplicate_ids_and_false_source_shapes(self):
        with self.assertRaisesRegex(ValueError, "unique"):
            self.bundle([{"token": "a"}], [{"sample_id": "same", "target": 1}] * 2, {"token":"text"})
        with self.assertRaises(ValueError):
            prepare_development_inputs(b'{"source":{}}', source_sha256="0"*64)

    def test_incompatible_cohorts_are_rejected_before_publication_without_echoing_labels(self):
        ranking = {"sample_id": "question", "target": {"valid": 1}, "candidate_ids": ["valid", "alternative"]}
        scalar = {"sample_id": "scalar", "target": 1}
        for cases in ([scalar, ranking], [ranking, scalar], [scalar | {"target": True}],
                      [scalar | {"target": "hidden-label"}], [ranking | {"candidate_ids": ["valid", "valid"]}],
                      [ranking | {"candidate_ids": "valid"}], [ranking | {"target": {"hidden-label": 1}}],
                      [ranking | {"target": {"valid": 0}}], [ranking | {"target": {"valid": True}}],
                      [ranking | {"target": {"valid": -1}}]):
            with self.subTest(cases=cases), self.assertRaises(ValueError) as failure:
                self.bundle([{"input": 1}], cases, {"input": "number"})
            self.assertNotIn("hidden-label", str(failure.exception))

    def test_adapter_candidate_pools_must_match_protected_cases(self):
        row = {"sample_id": "sample", "candidate_ids": ["first", "second"]}
        case = row | {"target": {"second": 1}}
        schema = {"format": "ranking"}
        prepared = self.bundle({"development": [row]}, [case], schema)
        self.assertNotIn(b"target", prepared.features)
        for rows in ([row, row], [row | {"sample_id": "other"}], [row | {"candidate_ids": ["first"]}],
                     [row | {"target": case["target"]}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "Ranking features"):
                self.bundle({"development": rows}, [case], schema)

    def test_exact_separate_keys_and_input_pin(self):
        pins = development_registration(*self.args, **self.versions)
        self.assertEqual(pins.sample_count, 1)
        self.assertEqual(pins.feature.sha256, pins.handle.content_sha256)
        self.assertIn("/research", "/" + pins.feature.key)
        self.assertTrue(pins.cases.key.startswith(
            f"research-development-cases/{self.scope.workspace_id}/{self.scope.project_id}/{pins.split_id}/"))
        self.assertNotIn(pins.cases.sha256, repr(pins))
        self.assertNotIn(b"990001", self.prepared.features)
        self.assertIn(b"990001", self.prepared.development_cases)
        self.assertNotEqual(development_registration(*self.args, **(self.versions | {"feature_version": "replacement"}))
                            .manifest_sha256, pins.manifest_sha256)
        with self.assertRaises(InvalidBenchmarkImport):
            development_registration(*self.args, **(self.versions | {"case_version": "null"}))
        with self.assertRaises(InvalidBenchmarkImport):
            development_registration(*self.args[:3], replace(self.prepared, development_cases=b"[]"), **self.versions)

    def test_verified_pins_are_required_before_opening_registry_transaction(self):
        connection = Mock()
        with self.assertRaises(PermissionError):
            register_development_dataset(connection, self.scope, dataset_id=self.dataset, version_id=self.version,
                name="Forecast", prepared=self.prepared, **self.versions,
                verify_features=Mock(), verify_cases=Mock(side_effect=PermissionError))
        connection.transaction.assert_not_called()

    def test_registration_creates_only_one_development_split(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(False,), ("active",), None, None, (1,), (True,)]
        feature, cases = Mock(), Mock()
        pins = register_development_dataset(connection, self.scope, dataset_id=self.dataset, version_id=self.version,
            name="Forecast", prepared=self.prepared, **self.versions, verify_features=feature, verify_cases=cases)
        feature.assert_called_once_with(pins.feature)
        cases.assert_called_once_with(pins.cases)
        sql = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertEqual(sum("INSERT INTO ar.benchmark_splits" in s for s in sql), 1)
        self.assertTrue(any("'numeric_development'" in s for s in sql))
        self.assertFalse(any("holdout" in s or "INSERT INTO ar.corpus" in s for s in sql))
        self.assertIn("status='frozen'", sql[-3])
        self.assertIn("INSERT INTO ar.numeric_development_features", sql[-1])
        self.assertEqual(cursor.execute.call_args.args[1], (
            self.scope.workspace_id, self.scope.project_id, self.dataset, self.version, pins.manifest_sha256,
            "features-1", pins.feature.sha256, pins.handle.schema_sha256, pins.feature.size_bytes, pins.handle.media_type))

        cursor.reset_mock()
        case = pins.cases
        cursor.fetchone.side_effect = [(False,), ("active",), ("Forecast",),
            (self.dataset,pins.manifest_sha256,"frozen","numeric_development",case.sha256,
             1,case.bucket,case.key,case.version_id,case.size_bytes)]
        self.assertEqual(register_development_dataset(connection, self.scope, dataset_id=self.dataset, version_id=self.version,
            name="Forecast", prepared=self.prepared, **self.versions, verify_features=feature, verify_cases=cases), pins)
        self.assertFalse(any("INSERT INTO" in c.args[0] for c in cursor.execute.call_args_list))

    def test_movie_coverage_is_persisted_as_provenance(self):
        from research.evaluation.movie_ranking import synthetic_bundle

        content = synthetic_bundle()
        prepared = prepare_development_inputs(content, source_sha256=sha256(content).hexdigest())
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(False,), ("active",), None, None, (1,), (True,)]
        register_development_dataset(connection, self.scope, dataset_id=self.dataset, version_id=self.version,
            name="Movie Ranking", prepared=prepared, **self.versions, verify_features=Mock(), verify_cases=Mock())
        source = next(call.args[1][-1] for call in cursor.execute.call_args_list
                      if "INSERT INTO ar.dataset_versions" in call.args[0])
        self.assertEqual(json.loads(source), json.loads(content)["source"])
        self.assertNotIn(b"coverage", prepared.features)


    def test_publisher_uses_separate_scoped_stores_and_stages_exact_versions(self):
        from research.development.scoped_lab_python import storage_request_allowed
        from research.persistence.staged_assets import StagedAssets

        features, cases, staging = Mock(), Mock(), Mock()
        features.put_stream.return_value, cases.put_stream.return_value = "features-1", "cases-1"
        publisher = ScopedDevelopmentPublisher(self.scope, features, cases, staging)
        pins = development_registration(*self.args, **self.versions)
        with self.assertRaises(PermissionError):
            publisher.publish(Scope(workspace_id=uuid4(), project_id=uuid4()), pins.feature.key,
                              self.prepared.features, pins.cases.key, self.prepared.development_cases)
        self.assertFalse(features.put_stream.called)
        self.assertEqual(publisher.publish(self.scope, pins.feature.key, self.prepared.features,
                                          pins.cases.key, self.prepared.development_cases), ("features-1", "cases-1"))
        self.assertEqual(features.put_stream.call_args.args[0:2], ("ar-sources", pins.feature.key))
        self.assertEqual(cases.put_stream.call_args.args[0:2], ("ar-benchmarks", pins.cases.key))
        ledger = StagedAssets(None, self.scope)
        for role, ref in (("feature-import", pins.feature), ("case-import", pins.cases)):
            self.assertTrue(ledger._owns_key(ref.bucket, ref.key))
            self.assertTrue(storage_request_allowed(role, self.scope, "PutObject",
                                                   {"Bucket": ref.bucket,"Key": ref.key}))
        self.assertFalse(storage_request_allowed("runner", self.scope, "GetObject",
                         {"Bucket": pins.cases.bucket, "Key": pins.cases.key, "VersionId": pins.cases.version_id}))
        self.assertFalse(storage_request_allowed("feature-import", self.scope, "PutObject",
                         {"Bucket": pins.cases.bucket, "Key": pins.cases.key}))


    def test_authorized_web_import_verifies_complete_bytes_instead_of_an_excerpt(self):
        from urllib.parse import urlsplit
        from research.knowledge.public_references import fetch_public_dataset_bundle
        url = "https://datasets.example/development.json"
        data = json.dumps({
            "source": {"origin": "public_web", "reference": url, "license": "CC0-1.0",
                       "source_sha256": "b" * 64},
            "feature_schema": {"tokens": "list of text tokens"}, "features": [{"tokens": ["token"]}],
            "development_cases": [{"sample_id": "sample", "target": 1}],
        }).encode()
        digest = sha256(data).hexdigest()
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/json"
        response.getheader.return_value = "identity"
        response.read.return_value = data
        with self.assertRaisesRegex(ValueError, "approved HTTPS"):
            fetch_public_dataset_bundle(url, set(), expected_sha256=digest)
        with patch("research.knowledge.public_references._approved_connection",
                   return_value=(urlsplit(url), connection)):
            self.assertEqual(fetch_public_dataset_bundle(url, {"datasets.example"}, expected_sha256=digest).sample_count, 1)
            with self.assertRaisesRegex(ValueError, "checksum"):
                fetch_public_dataset_bundle(url, {"datasets.example"}, expected_sha256="c"*64)


    def test_input_uses_runtime_media_allowlist_instead_of_a_single_feature_format(self):
        data = {
            "source": {"origin": "upload", "reference": "measurements.csv", "license": "Owner supplied",
                       "source_sha256": "b" * 64},
            "feature_schema": {"item_id": "text", "weight": "number"}, "feature_media_type": "text/csv",
            "features": "item_id,weight\nexample,2\n",
            "development_cases": [{"sample_id": "sample", "target": 1}],
        }
        body = json.dumps(data).encode()
        prepared = prepare_development_inputs(body, source_sha256=sha256(body).hexdigest())
        self.assertEqual(prepared.features, b"item_id,weight\nexample,2\n")
        self.assertEqual(development_registration(*self.args[:3], prepared, **self.versions).handle.media_type, "text/csv")

    def test_shared_import_claim_leaves_legacy_retrieval_rows_alone(self):
        from research.evaluation.private_import import process_queued_import

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(False,), None]
        self.assertFalse(process_queued_import(
            connection, None, workspace_id=self.scope.workspace_id, project_id=self.scope.project_id,
            numeric_publisher=Mock()))
        query, parameters = cursor.execute.call_args.args
        self.assertIn("AND numeric_spec IS NOT NULL", query)
        self.assertIn("FOR UPDATE SKIP LOCKED", query)
        self.assertEqual(parameters, (self.scope.workspace_id, self.scope.project_id))
