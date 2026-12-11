import json
from hashlib import sha256
from unittest import TestCase

from benchmarks.intelligence_v1.freeze import assets
from research.evaluation.architecture_benchmark_numeric import score_frozen_forecast, score_frozen_retrieval


class PilotNumericTest(TestCase):
    def evaluate(self, task, expected):
        packet = assets()[f"evaluator_only/{task}.json"]
        return expected(packet, sha256(packet).hexdigest())

    def test_forecast_scores_exact_frozen_predictions_not_self_report(self):
        for task in ("FOR-01", "FOR-03"):
            def compare(data, digest):
                row = json.loads(data)["confirmation"][0]
                origin = str(row["origin"])
                equal = score_frozen_forecast(task, digest, data, {origin: row["baseline"]})
                self.assertEqual(equal.baseline, equal.candidate)
                self.assertFalse(equal.minimum_gain_met)
                exact = score_frozen_forecast(task, digest, data, {origin: row["target"]})
                self.assertEqual((exact.samples, exact.candidate), (24, 0))
                self.assertTrue(exact.minimum_gain_met)
                for bad in ({}, {origin:[float("nan")]*24}, {origin: [0]}, {origin:[True]*24}):
                    with self.assertRaises(ValueError):
                        score_frozen_forecast(task, digest, data, bad)
            self.evaluate(task, compare)

    def test_retrieval_scores_and_checks_frozen_candidates_and_subgroup(self):
        for task in ("RET-01", "RET-03"):
            public = assets()[f"public/{task}.json"]
            def compare(data, digest):
                conf = json.loads(data)["confirmation"]
                base = conf.get("baseline_ranking", conf.get("prior_ranking"))
                equal = score_frozen_retrieval(task, digest, data, base, public_sha256=sha256(public).hexdigest(), public_bytes=public)
                self.assertEqual(equal.baseline, equal.candidate)
                self.assertFalse(equal.minimum_gain_met)
                exact = score_frozen_retrieval(task, digest, data, conf["relevant_ids"], public_sha256=sha256(public).hexdigest(), public_bytes=public)
                self.assertEqual(exact.candidate, 1.0)
                self.assertTrue(exact.minimum_gain_met)
                bad = dict(base)
                bad[next(iter(bad))] = ["not_in_frozen_set"]
                with self.assertRaises(ValueError):
                    score_frozen_retrieval(task, digest, data, bad, public_sha256=sha256(public).hexdigest(), public_bytes=public)
            self.evaluate(task, compare)
