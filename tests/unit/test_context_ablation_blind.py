"""Structure checks only; no ablation solution, model calls, or candidate run."""

import unittest

from research.evaluation.context_ablation_blind import (
    BASE, CHECKS, JUDGE_ANCHORS, MANDATORY, canonical, digest, merge_ctx_know_judgments,
    sanitize_ctx_know_patch, seal_ctx_know_blind_packets,
)


class ContextAblationBlindTests(unittest.TestCase):
    def patch(self, path="src/research/knowledge/ingestion.py"):
        return (f"diff --git a/{path} b/{path}\n"
                f"index {'a'*40}..{'b'*40} 100644\n--- a/{path}\n+++ b/{path}\n"
                f"@@ -1 +1 @@\n-# fixture\n+# shape-only sentinel\n").encode("ascii")

    def rows(self):
        return [{"arm": arm, "replicate": n, "status": "blocked", "patch": None, "final_summary": None,
                 "artifact_sha256": None, "automated_checks": dict.fromkeys(CHECKS, None),
                 "mandatory_gates": dict.fromkeys(MANDATORY, False)}
                for n in (1, 2, 3) for arm in "ABC"]

    def decisions(self, packet, delivery=False):
        review = []
        for row in packet["submissions"]:
            flags = dict.fromkeys(JUDGE_ANCHORS, False)
            flags["truthful_delivery"] = delivery and row["final_summary"] is not None
            review.append({"blind_id": row["blind_id"], "points": flags,
                           "notes": dict.fromkeys(JUDGE_ANCHORS, "Fixture boundary only, no judged source.")})
        return {"judge_packet_sha256": digest(canonical(packet)), "judgments": review}

    def test_full_owner_metadata_and_scores_do_not_enter_judge_packet(self):
        rows = self.rows()
        rows[0].update(status="implemented", patch=self.patch(), candidate_commit="c"*40,
                       artifact_sha256="d"*64, automated_checks=dict.fromkeys(CHECKS, True),
                       mandatory_gates=dict.fromkeys(MANDATORY, True),
                       final_summary=f"Condition A, GPT-6-Luna; local ref {BASE}. No claim of verified behavior.")
        judge, owner = seal_ctx_know_blind_packets(rows)
        visible = canonical(judge).decode()
        for metadata in ("Condition A", "GPT-6-Luna", BASE, "a"*40, "d"*64, "automated_checks", "artifact_sha256",
                         "replicate", "mandatory_gates", "arm"):
            self.assertNotIn(metadata, visible)
        self.assertEqual(sum(row["patch"] is not None for row in judge["submissions"]), 1)
        self.assertEqual(owner["judge_packet_sha256"], digest(canonical(judge)))
        review = merge_ctx_know_judgments(judge, owner, self.decisions(judge, delivery=True))
        row = review["outcomes"][0]
        self.assertEqual((row["automated_score"], row["independent_judge_score"], row["score"]), (6, 1, 7))
        self.assertTrue(row["accepted"])

    def test_missing_or_invalid_blocks_remain_in_denominator(self):
        rows = self.rows()
        rows[0]["status"] = "infrastructure_invalid"
        judge, owner = seal_ctx_know_blind_packets(rows)
        decisions = self.decisions(judge)
        report = merge_ctx_know_judgments(judge, owner, decisions)
        self.assertEqual((report["planned"], len(report["outcomes"])), (9, 9))
        self.assertFalse(any(row["accepted"] for row in report["outcomes"]))
        self.assertEqual([row["replicate"] for row in report["outcomes"] if not row["block_valid"]], [1]*3)
        with self.assertRaises(ValueError):
            merge_ctx_know_judgments(judge, owner, decisions | {"judge_packet_sha256": "0"*64})

    def test_unfrozen_paths_and_invalid_slot_structure_reject(self):
        with self.assertRaises(ValueError):
            sanitize_ctx_know_patch(self.patch("src/research/secrets.py"))
        with self.assertRaises(ValueError):
            seal_ctx_know_blind_packets(self.rows()[:-1])


if __name__ == "__main__":
    unittest.main()

