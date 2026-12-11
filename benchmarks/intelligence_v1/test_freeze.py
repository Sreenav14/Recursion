"""No-provider verification of frozen synthetic pilot assets."""
import json
import unittest

from benchmarks.intelligence_v1.freeze import assets, digest, mean_ndcg3, packs


class PilotFixtureVerification(unittest.TestCase):
    def test_public_private_pins_and_common_intervention(self):
        files = assets()
        manifest = json.loads(files["owner_manifest.json"])
        self.assertEqual(len(manifest["tasks"]), 12)
        self.assertEqual(len(files), 25)
        for record in manifest["tasks"]:
            task = record["task"]
            pub = files[record["public_path"]]
            private = files[record["evaluator_only_path"]]
            self.assertEqual(digest(pub), record["public_sha256"])
            self.assertEqual(digest(private), record["evaluator_only_sha256"])
            self.assertEqual(json.loads(pub)["task"], task)
            self.assertEqual(json.loads(private)["role"], "evaluator_only")
            self.assertNotIn("confirmation", json.loads(pub))
            self.assertNotIn("confirmation_features", json.loads(pub))
            self.assertNotIn("mandatory", json.loads(pub))
            if task.endswith("03"):
                self.assertEqual(record["negative_feedback_stage"], "frozen public dossier")
                self.assertIn("prior_independent_aggregate", json.loads(pub))
        self.assertEqual(files, assets())

    def test_retrieval_independent_baseline_and_partitions(self):
        for task in ("RET-01", "RET-03"):
            pub, private = packs()[task]
            secret = private["confirmation"]
            self.assertFalse(set(secret["queries"]) & set(pub["development_queries"]))
            self.assertEqual(set(secret["queries"]), set(secret["relevant_ids"]))
            allowed = set(pub["candidate_ids"])
            self.assertTrue(all(set(qrels) <= allowed for qrels in secret["relevant_ids"].values()))
        _, private = packs()["RET-01"]
        secret = private["confirmation"]
        self.assertEqual(
            mean_ndcg3(secret["baseline_ranking"], secret["relevant_ids"]), secret["baseline_value"])
        self.assertLess(secret["baseline_value"] + private["gates"]["minimum_confirmation_absolute_gain"], 1)
        with self.assertRaises(ValueError):
            mean_ndcg3({"q":["a","a"]}, {"q":["a"]})

    def test_forecast_confirmation_targets_never_become_history(self):
        for task in ("FOR-01", "FOR-03"):
            pub, private = packs()[task]
            [secret] = private["confirmation"]
            [features] = private["confirmation_features"]
            self.assertEqual(secret["origin"], 72)
            self.assertEqual(features["origin"], secret["origin"])
            self.assertEqual(features["history"], [point["y"] for point in pub["observations"]])
            self.assertEqual(len(features["history"]), 72)
            self.assertNotIn("target", features)
            self.assertEqual(len(secret["target"]), 24)
            self.assertEqual(len(secret["baseline"]), 24)

    def test_no_prior_compatibility_solution_or_unlabelled_gold_in_public(self):
        public, private = packs()["ENG-03"]
        self.assertEqual(set(public["frozen_tree"]), {"package.py"})
        self.assertEqual(public["frozen_tree"], packs()["ENG-01"][0]["frozen_tree"])
        self.assertNotIn("cases", public)
        self.assertNotIn("expected", public)
        self.assertEqual(len(private["confirmation"]["cases"]), 4)
        for task in ("RET-02", "ENG-02", "FOR-02", "EVI-02"):
            self.assertEqual(packs()[task][1]["disposition"], "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()

