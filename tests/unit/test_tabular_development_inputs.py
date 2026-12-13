"""Generic numerical table preparation preserves the independent scoring boundary."""
import json
from hashlib import sha256
from unittest import TestCase

from research.evaluation.development_inputs import prepare_development_inputs


class TabularDevelopmentInputsTests(TestCase):
    def bundle(self, raw, **changes):
        return {"source": {"origin": "upload", "reference": "observations.csv",
                           "license": "User-declared permission", "source_sha256": sha256(raw.encode()).hexdigest()},
                "tabular": {"csv": raw, "delimiter": ",", "feature_columns": ["temperature", "pressure"],
                            "target_column": "response", "partition_column": "split"} | changes}

    def prepare(self, bundle):
        body = json.dumps(bundle).encode()
        return prepare_development_inputs(body, source_sha256=sha256(body).hexdigest())

    def test_arbitrary_column_names_and_partition_order(self):
        data = self.bundle("pressure,response,split,temperature\n1,15,training,10\n2,99,development,20\n3,25,training,30\n4,88,development,40\n")
        prepared = self.prepare(data)
        features = json.loads(prepared.features)
        cases = json.loads(prepared.development_cases)
        self.assertEqual(features["training"], [
            {"sample_id": "row-0", "features": [10.0, 1.0], "target": 15.0},
            {"sample_id": "row-2", "features": [30.0, 3.0], "target": 25.0}])
        self.assertEqual(features["development"], [
            {"sample_id": "row-1", "features": [20.0, 2.0]},
            {"sample_id": "row-3", "features": [40.0, 4.0]}])
        self.assertEqual(cases, [{"sample_id": "row-1", "target": 99.0},
                                 {"sample_id": "row-3", "target": 88.0}])
        self.assertIsNotNone(prepared.scalar_reference_attestation)
        self.assertEqual(prepared.sample_count, 2)
        self.assertEqual(prepared, self.prepare(data))

    def test_reject_unknown_partition_nonfinite_rows_and_target_as_feature(self):
        header = "temperature,pressure,response,split\n"
        valid = header + "1,2,3,training\n2,3,4,training\n3,4,5,development\n"
        for bundle in (
            self.bundle(valid, feature_columns=["temperature", "response"]),
            self.bundle(valid, partition_column="response"),
            self.bundle(valid.replace("development", "holdout")),
            self.bundle(valid.replace("3,4,5,development", "NaN,4,5,development")),
            self.bundle(valid.replace("3,4,5,development", "3,4,development")),
            self.bundle(valid.replace("2,3,4,training\n", "")),
            self.bundle(valid.replace("temperature,pressure", "temperature,temperature")),
        ):
            with self.subTest(bundle=bundle), self.assertRaises(ValueError):
                self.prepare(bundle)

    def test_reject_wrong_source_checksum_and_unapproved_origin(self):
        raw = "temperature,pressure,response,split\n1,2,3,training\n2,3,4,training\n3,4,5,development\n"
        for change in ({"source_sha256": "0"*64}, {"origin": "public_web"}):
            data = self.bundle(raw)
            data["source"].update(change)
            with self.assertRaises(ValueError):
                self.prepare(data)
