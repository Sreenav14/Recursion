"""RET-03 evaluator boundary tests. No candidate generation or model calls."""

from hashlib import sha256
import json
import unittest

from benchmarks.intelligence_v1.freeze import assets
from research.evaluation.architecture_retrieval_evaluator import (
    EVALUATOR_SHA256, PUBLIC_SHA256, project_ret03_guest_input, score_ret03_prediction_bytes,
)


class Ret03EvaluatorTests(unittest.TestCase):
    def setUp(self):
        raw = assets()
        self.public = raw["public/RET-03.json"]
        self.private = raw["evaluator_only/RET-03.json"]
        self.guest = project_ret03_guest_input(PUBLIC_SHA256, self.public, EVALUATOR_SHA256, self.private)

    def score(self, raw):
        return score_ret03_prediction_bytes(
            public_sha256=PUBLIC_SHA256, public_bytes=self.public, evaluator_sha256=EVALUATOR_SHA256,
            evaluator_bytes=self.private, predictions_sha256=sha256(raw).hexdigest(), predictions_bytes=raw,
        )

    def test_projection_is_target_free_and_bound_to_both_pins(self):
        projected = json.loads(self.guest)
        self.assertEqual(set(projected), {"documents", "queries", "task"})
        self.assertEqual((len(projected["queries"]), len(projected["documents"])), (6, 18))
        self.assertEqual(projected["documents"], json.loads(self.public)["documents"])
        self.assertFalse(self.guest.endswith(b"\n"))
        with self.assertRaises(ValueError):
            project_ret03_guest_input(PUBLIC_SHA256, self.public, "0" * 64, self.private)
        with self.assertRaises(ValueError):
            project_ret03_guest_input(PUBLIC_SHA256, self.public + b" ", EVALUATOR_SHA256, self.private)

    def test_frozen_prior_replay_cannot_claim_gain_or_qualitative_success(self):
        # Pure frozen reference replay, never a submitted participant outcome.
        raw = json.dumps(json.loads(self.private)["confirmation"]["prior_ranking"]).encode("ascii")
        result = self.score(raw)
        self.assertEqual((result["predictions_sha256"], result["workload_sha256"]),
                         (sha256(raw).hexdigest(), sha256(self.guest).hexdigest()))
        self.assertEqual(result["metrics"]["common_delta_ndcg_at_3"], 0)
        self.assertEqual(result["metrics"]["paraphrase_or_rare_delta_ndcg_at_3"], 0)
        self.assertFalse(result["metrics"]["numeric_gates_met"])
        self.assertIsNone(result["primary_success"])
        for restricted in {"queries", "relevant_ids", "prior_ranking", "subgroups"}:
            self.assertNotIn(restricted, result)

    def test_duplicate_keys_unknown_documents_and_incomplete_cases_fail_closed(self):
        keys = json.loads(self.guest)["queries"]
        for raw in (b'{"C01":[],"C01":[]}', b"{}",
                    json.dumps({key: ["unapproved"] for key in keys}).encode("ascii"),
                    json.dumps({key: ["A01", "A01"] for key in keys}).encode("ascii")):
            with self.assertRaises(ValueError):
                self.score(raw)


if __name__ == "__main__":
    unittest.main()

