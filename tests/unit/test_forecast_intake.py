"""The intake contract must keep second-year labels out of the feature lane."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from research.evaluation.forecast_intake import prepare_monthly_forecast
from research.evaluation.research_metrics import _regression
from research.experiments.workspace import ExperimentalWorkspace


def rows():
    return [{"month": f"{2017 + year}-{month:02d}", "value": year * 100 + month}
            for year in range(3) for month in range(1, 13)]


def prepare(source_rows=None, *, raw=None, **changes):
    raw = json.dumps(rows() if source_rows is None else source_rows).encode() if raw is None else raw
    args = dict(source_sha256=sha256(raw).hexdigest(), first_training_month="2017-01",
                forecast_origin="2017-12", last_development_month="2019-12", metric="mae")
    return prepare_monthly_forecast(raw, **(args | changes))


class MonthlyForecastIntakeTests(TestCase):
    def test_held_development_values_do_not_change_candidate_or_baseline_inputs(self):
        original = prepare()
        changed = rows()
        for row in changed[12:]:
            row["value"] += 91
        other = prepare(changed)
        self.assertEqual(original.features, other.features)
        self.assertEqual(original.baseline_manifest, other.baseline_manifest)
        self.assertNotEqual(original.development_cases, other.development_cases)
        self.assertNotEqual(original.import_receipt, other.import_receipt)
        self.assertNotIn(original.development_cases, repr(original).encode())
        features = json.loads(original.features)
        cases = json.loads(original.development_cases)
        self.assertEqual(set(features), {"training", "forecast_months"})
        self.assertEqual(len(features["training"]), 12)
        self.assertEqual(features["forecast_months"], [row["sample_id"] for row in cases])
        pins = json.loads(original.import_receipt)
        for key, body in (("features", original.features), ("development_cases", original.development_cases),
                          ("baseline_manifest", original.baseline_manifest)):
            self.assertEqual(pins[key], {"sha256": sha256(body).hexdigest(), "size_bytes": len(body)})

    def test_manifest_baseline_matches_object_runner_contract_and_never_refits(self):
        prepared = prepare()
        manifest = json.loads(prepared.baseline_manifest)
        workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=prepared.baseline_version)
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / workspace.entrypoint).write_text(workspace.files[0].content, encoding="utf-8")
            (root / "features").write_bytes(prepared.features)
            completed = subprocess.run([sys.executable, "-I", "-B", workspace.entrypoint,
                                        "features", "predictions.json", "model.bin"], cwd=root,
                                       capture_output=True, timeout=15, check=True)
            self.assertEqual(completed.stdout, b"")
            self.assertFalse((root / "model.bin").exists())
            predictions = json.loads((root / "predictions.json").read_bytes())
        targets = [row["target"] for row in json.loads(prepared.development_cases)]
        self.assertEqual(predictions, list(range(1, 13)) * 2)
        self.assertEqual(_regression(predictions, targets, "mae"), 150)
        self.assertEqual(_regression(predictions[:12] + targets[:12], targets, "mae"), 100)

    def test_rejects_invalid_months_extent_targets_and_pins(self):
        for args in ({"source_sha256": "0"*64}, {"forecast_origin": "2017-11"},
                     {"last_development_month": "2019-13"}, {"last_development_month": "2099-01"},
                     {"metric": "ndcg_at_k"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                prepare(**args)
        bad_row = [
            {"month": "2017-01", "value": 2},
            {"month": "2017-02", "value": True},
            {"month": "2017-02", "value": 10**13},
            {"month": "2017-02", "value": 2, "target": 42},
        ]
        for replacement in bad_row:
            broken = rows()
            broken[1] = replacement
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                prepare(broken)
        with self.assertRaises(ValueError):
            prepare(raw=json.dumps(rows()).encode().replace(b'"value": 1,', b'"value": 1, "value": 1,', 1)
                    .replace(b'"value": 1}', b'"value": 1, "value": 1}', 1))
        with self.assertRaises(ValueError):
            prepare(raw=json.dumps(rows()).encode().replace(b'"value": 1}', b'"value": NaN}', 1))

