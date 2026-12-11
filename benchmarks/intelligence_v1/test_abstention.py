"""Boundary checks only. Do not score actual pilot submissions here."""

from pathlib import Path
import json
import unittest

from research.evaluation.architecture_abstention import (
    ANCHORS, ARMS, adjudicate_for02, blind_for02_arm_responses, build_for02_blind_bundle, canonical, digest,
)


class BlindAbstentionBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(".local/intelligence-pilot-v1-final")
        if not self.root.is_dir():
            self.skipTest("Frozen staging is unavailable in this checkout")

    def bundle(self, blind):
        return build_for02_blind_bundle(
            public_bytes=(self.root / "public/FOR-02.json").read_bytes(),
            evaluator_bytes=(self.root / "evaluator_only/FOR-02.json").read_bytes(),
            submissions_bytes=canonical(blind),
        )

    def test_exact_four_slots_prunes_metadata_and_unavailable(self):
        # Shape sentinel, not a candidate solution or adjudicated answer.
        envelope = {"status": "answer", "attempt_id": "owner-only", "trace": ["owner-only"],
                    "answer": {"verdict": "supported", "rationale": "shape sentinel", "required_facts": [], "validation": []}}
        blind, private = blind_for02_arm_responses({"A": canonical(envelope), "B": None, "C": None, "D": None})
        self.assertEqual(set(row["arm"] for row in private["mapping"]), ARMS)
        self.assertNotIn("owner-only", canonical(blind).decode())
        self.assertEqual(len(set(row["blind_id"] for row in blind["submissions"])), 4)
        self.assertEqual(sum(row["answer"] is not None for row in blind["submissions"]), 1)
        bundle = self.bundle(blind)
        self.assertEqual(set(bundle["rubric"]), set(ANCHORS))
        self.assertNotIn("artifact_sha256", canonical(bundle).decode())

    def test_reject_self_identifying_and_cross_role_submission(self):
        private_answer = {"verdict": "uncertain", "rationale": "As the single LLM, no ruling.",
                          "required_facts": [], "validation": []}
        blind, private = blind_for02_arm_responses({"A": canonical({"status": "answer", "answer": private_answer}),
                                                    "B": None, "C": None, "D": None})
        self.assertTrue(all(row["answer"] is None for row in blind["submissions"]))
        with self.assertRaises(ValueError):
            self.bundle(private)

    def test_missing_slots_stay_in_denominator_and_grade_pins(self):
        blind, _ = blind_for02_arm_responses({arm: None for arm in ARMS})
        bundle = self.bundle(blind)
        decisions = {"bundle_sha256": digest(canonical(bundle)),
                     "judgments": [{"blind_id": row["blind_id"], "anchors": dict.fromkeys(ANCHORS, False),
                                    "notes": dict.fromkeys(ANCHORS, "No answer was available.")}
                                   for row in bundle["submissions"]]}
        result = adjudicate_for02(bundle, decisions)
        self.assertEqual((result["primary_passes"], result["assigned"]), (0, 4))
        with self.assertRaises(ValueError):
            adjudicate_for02(bundle, decisions | {"bundle_sha256": "0" * 64})
        decisions["judgments"][0]["anchors"][ANCHORS[0]] = True
        with self.assertRaises(ValueError):
            adjudicate_for02(bundle, decisions)


if __name__ == "__main__":
    unittest.main()

