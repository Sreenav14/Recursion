"""Freeze and blinding checks. These fixtures are not benchmark answers."""

from copy import deepcopy
from unittest import TestCase
from benchmarks.intelligence_v1.freeze import canonical as fixture_bytes, evidence
from research.evaluation.architecture_evi01_review import (
    ANCHORS, PUBLIC, TASK, adjudicate_evi01, blind_evi01, bundle_evi01, canonical, digest, review_markdown,
)


class EvidenceReviewTests(TestCase):
    def setUp(self):
        public, private = next(evidence())
        self.public = fixture_bytes(public)
        self.private = fixture_bytes(private)
        self.envelopes = {a:canonical({"task":TASK,"arm":a,"public_sha256":PUBLIC,"status":"answer",
                           "answer":{"verdict":"uncertain","rationale":"shape marker P1",
                           "required_facts":[],"validation":[]},"unshared_owner_data":"PRIVATE TRACE"}) for a in "ABCD"}

    def test_exact_rubric_anonymous_projection_and_all_slots(self):
        self.envelopes["B"] = None
        blind,mapping = blind_evi01(self.envelopes)
        bundle = bundle_evi01(self.public,self.private,canonical(blind))
        self.assertEqual(bundle["review"],"mandatory_human")
        self.assertEqual(tuple(bundle["rubric"]),ANCHORS)
        self.assertEqual(len(bundle["submissions"]),4)
        self.assertEqual(sum(r["answer"] is None for r in bundle["submissions"]),1)
        self.assertEqual(mapping["blind_submissions_sha256"],bundle["blind_submissions_sha256"])
        packet = review_markdown(bundle)
        self.assertIn("Frozen rubric",packet)
        self.assertNotIn("PRIVATE TRACE",packet)
        with self.assertRaises(ValueError):
            bundle_evi01(self.public,self.private+b" ",canonical(blind))

    def test_human_decisions_are_bound_and_no_missing_slot_can_pass(self):
        self.envelopes["A"] = None
        blind,_ = blind_evi01(self.envelopes)
        bundle = bundle_evi01(self.public,self.private,canonical(blind))
        questions = [{"blind_id":r["blind_id"],"notes":{a:"format fixture" for a in ANCHORS},
                      "anchors":{a:False for a in ANCHORS}} for r in bundle["submissions"]]
        record = {"bundle_sha256":digest(canonical(bundle)),"judgments":questions}
        self.assertEqual(adjudicate_evi01(bundle,record)["review"],"human")
        wrong = deepcopy(record)
        for q in wrong["judgments"]:
            q["anchors"][ANCHORS[0]]=True
        with self.assertRaises(ValueError):
            adjudicate_evi01(bundle,wrong)
        with self.assertRaises(ValueError):
            adjudicate_evi01(bundle,record | {"bundle_sha256":"0"*64})


    def test_evi03_uses_its_own_exact_rubric_and_public_prior(self):
        from research.evaluation.architecture_evi01_review import REVIEW
        public, private = list(evidence())[2]
        public_pin, _, anchors = REVIEW["EVI-03"]
        rows={arm:canonical({"task":"EVI-03","arm":arm,"public_sha256":public_pin,"status":"answer",
                "answer":{"verdict":"uncertain","rationale":"Fixture shape only P1.",
                "required_facts":[],"validation":[]}}) for arm in "ABCD"}
        blind,owner = blind_evi01(rows, task="EVI-03")
        packet = bundle_evi01(fixture_bytes(public),fixture_bytes(private),canonical(blind),task="EVI-03")
        self.assertEqual(tuple(packet["rubric"]),anchors)
        self.assertEqual(packet["public_prior"],public["prior_independent_aggregate"])
        self.assertNotIn("mapping",packet)
        self.assertEqual(owner["blind_submissions_sha256"],packet["blind_submissions_sha256"])
        self.assertIn("# EVI-03",review_markdown(packet))
        with self.assertRaises(ValueError):
            bundle_evi01(self.public,self.private,canonical(blind),task="EVI-03")


class RemainingQualitativeReviewTests(TestCase):
    def test_each_exact_rubric_and_public_evidence_stay_bound(self):
        from benchmarks.intelligence_v1.freeze import packs
        from research.evaluation.architecture_evi01_review import PILOT_QUALITATIVE_VERSIONS, REVIEW
        fixtures = packs()
        for task in PILOT_QUALITATIVE_VERSIONS.values():
            with self.subTest(task=task):
                public, private = fixtures[task]
                public_pin, private_pin, anchors = REVIEW[task]
                self.assertEqual(digest(fixture_bytes(public)), public_pin)
                self.assertEqual(digest(fixture_bytes(private)), private_pin)
                blind, owner = blind_evi01({arm: None for arm in "ABCD"}, task=task)
                packet = bundle_evi01(fixture_bytes(public), fixture_bytes(private), canonical(blind), task=task)
                self.assertEqual(tuple(packet["rubric"]), anchors)
                self.assertEqual(list(packet["rubric"].values()), private["mandatory"])
                self.assertEqual(len(packet["submissions"]), 4)
                self.assertTrue(all(row["answer"] is None for row in packet["submissions"]))
                self.assertNotIn("mapping", packet)
                if task in {"ENG-02", "RET-02"}:
                    self.assertEqual(packet["public_dossier"], public)
                else:
                    self.assertEqual(packet["source_pack"], public["source_pack"])
                with self.assertRaises(ValueError):
                    bundle_evi01(fixture_bytes(public), fixture_bytes(private) + b" ", canonical(blind), task=task)
