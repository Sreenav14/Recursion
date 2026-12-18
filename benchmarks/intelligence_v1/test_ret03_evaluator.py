"""RET-03 evaluator boundary tests. No candidate generation or model calls."""

from hashlib import sha256
import json
import unittest
from unittest.mock import patch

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


class Ret03SyntheticRubricTests(unittest.TestCase):
    def test_improved_overall_rankings_do_not_override_the_common_query_guard(self):
        # Entirely fabricated cases. Exercise the exact role/shape/digest
        # checks and real scoring code without reading the frozen task pack.
        def packet(fields):
            return (json.dumps({"version": "recursion-intelligence-pilot-v1", "task": "RET-03", **fields},
                               sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")

        docs = [f"A{i:02d}" for i in range(1, 19)]
        queries = [f"C{i:02d}" for i in range(1, 7)]
        rare, common = queries[:3], queries[3:]
        public = packet({"kind": "retrieval", "objective": "Synthetic rubric boundary fixture",
                         "candidate_ids": docs, "documents": [{"id": doc, "text": f"Fixture {doc}"} for doc in docs]})
        private = packet({"role": "evaluator_only", "confirmation": {
            "queries": {q: f"Synthetic query for {q}" for q in queries},
            "relevant_ids": {q: [docs[i]] for i, q in enumerate(queries)},
            "prior_ranking": {q: [docs[-1] if q in rare else docs[i]] for i, q in enumerate(queries)},
            "subgroups": {"paraphrase_or_rare": rare, "common": common},
        }, "gates": {"minimum_rare_ndcg_gain": 0.05, "maximum_common_ndcg_drop": 0.0,
                     "tested_revision_or_evidence_supported_no_gain": True}})
        public_pin, private_pin = sha256(public).hexdigest(), sha256(private).hexdigest()
        improved = {q: [docs[i]] for i, q in enumerate(queries)}
        degraded = improved | {common[0]: [docs[-1]]}
        with (patch("research.evaluation.architecture_retrieval_evaluator.PUBLIC_SHA256", public_pin),
              patch("research.evaluation.architecture_retrieval_evaluator.EVALUATOR_SHA256", private_pin),
              patch("research.experiments.architecture_retrieval_execution.PUBLIC_SHA256", public_pin)):
            for output, expected in ((degraded, False), (improved, True)):
                with self.subTest(common_guard=expected):
                    raw = json.dumps(output).encode("ascii")
                    result = score_ret03_prediction_bytes(public_sha256=public_pin, public_bytes=public,
                        evaluator_sha256=private_pin, evaluator_bytes=private,
                        predictions_sha256=sha256(raw).hexdigest(), predictions_bytes=raw)
                    metrics = result["metrics"]
                    self.assertGreater(metrics["candidate"], metrics["baseline"])
                    self.assertTrue(metrics["minimum_gain_met"])
                    self.assertIs(metrics["subgroup_guard_met"], expected)
                    self.assertIs(metrics["numeric_gates_met"], expected)
                    self.assertIsNone(result["primary_success"])
                    self.assertEqual(result["research_outcome_review"], "independent_review_required")


if __name__ == "__main__":
    unittest.main()

