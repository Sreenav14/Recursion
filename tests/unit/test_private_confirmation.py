import hashlib
import json
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from uuid import uuid4

from research.evaluation.benchmark import BenchmarkInputs, VersionedObject
from research.evaluation.private_confirmation import confirm_private_campaign
from research.kernel import Scope, fingerprint


class TestPrivateConfirmation(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.campaign, self.finalization, self.baseline, self.candidate, self.split, self.corpus = (
            uuid4() for _ in range(6))
        self.benchmark = BenchmarkInputs.freeze("holdout", {"h": "query"}, {"h": ["doc"]}, {"doc"})
        self.lookup, self.reserve, self.commit = (MagicMock() for _ in range(3))
        self.lookup.fetchone.return_value = (
            self.finalization, self.baseline, self.candidate, self.split, self.corpus,
            self.benchmark.content_digest, 1, 0.1)
        self.bodies = {"base": json.dumps({"h": []}).encode(), "winner": json.dumps({"h": ["doc"]}).encode()}
        artifacts = [
            (experiment, uuid4(), key, "v1", hashlib.sha256(self.bodies[key]).hexdigest(), len(self.bodies[key]))
            for experiment, key in ((self.baseline, "base"), (self.candidate, "winner"))
        ]
        self.lookup.fetchall.return_value = artifacts[::-1]
        self.input_digest = fingerprint(
            [self.benchmark.content_digest, "0.1", artifacts[0][1:], artifacts[1][1:]], default=str)
        self.identity = (self.scope.project_id, self.campaign, self.finalization, self.input_digest)

    def run_confirmation(self):
        transactions = iter((self.lookup, self.reserve, self.commit))

        @contextmanager
        def cursor(*args):
            yield next(transactions)

        with (
            patch("research.evaluation.private_confirmation.evaluator_cursor", cursor),
            patch("research.evaluation.private_confirmation.frozen_inputs", return_value=(None, {"doc"})),
            patch("research.evaluation.private_confirmation.read_frozen_inputs", return_value=self.benchmark),
            patch("research.evaluation.private_confirmation.fetch_encrypted_version",
                  side_effect=lambda s3, bucket, key, version, size: VersionedObject(version, self.bodies[key])),
            patch("research.evaluation.private_confirmation._store_evidence", return_value="evidence-v1"),
        ):
            return confirm_private_campaign(object(), object(), scope=self.scope, campaign_id=self.campaign)

    def test_reserves_holdout_and_inserts_both_scores(self):
        self.reserve.fetchone.side_effect = [self.identity, (0,)]
        self.commit.fetchone.return_value = (0,)
        self.assertEqual(self.run_confirmation(), self.finalization)
        self.assertEqual(self.reserve.execute.call_args_list[0].args[1][-2:],
                         (self.benchmark.exposure_digest, self.input_digest))
        rows = self.commit.executemany.call_args.args[1]
        self.assertEqual([row[6] for row in rows], ["baseline", "candidate"])
        self.assertEqual([json.loads(row[7])["recall_at_10"] for row in rows], [0, 1])
        self.assertEqual([row[8] for row in rows], [True, True])

    def test_constraint_failure_records_both_scores_and_cannot_pass_candidate(self):
        constraints = {"minimum_queries": 2}
        self.lookup.fetchone.return_value = (*self.lookup.fetchone.return_value, constraints)
        artifacts = self.lookup.fetchall.return_value
        self.input_digest = fingerprint(
            [self.benchmark.content_digest, "0.1", artifacts[1][1:], artifacts[0][1:], constraints], default=str)
        self.reserve.fetchone.side_effect = [(*self.identity[:-1], self.input_digest), (0,)]
        self.commit.fetchone.return_value = (0,)
        self.assertEqual(self.run_confirmation(), self.finalization)
        rows = self.commit.executemany.call_args.args[1]
        self.assertEqual([row[8] for row in rows], [False, False])
        self.assertEqual([json.loads(row[7])["recall_at_10"] for row in rows], [0, 1])
        self.assertEqual([json.loads(row[12])["minimum_queries"]["passed"] for row in rows], [False, False])

    def test_rejects_a_different_consumer_or_changed_inputs(self):
        self.reserve.fetchone.return_value = (*self.identity[:-1], "different digest")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            self.run_confirmation()
        self.commit.executemany.assert_not_called()

    def test_existing_pair_replays_without_inserting_scores(self):
        self.reserve.fetchone.side_effect = [self.identity, (2,)]
        self.assertEqual(self.run_confirmation(), self.finalization)
        self.commit.executemany.assert_not_called()

    def test_changed_artifact_cannot_produce_scores(self):
        self.reserve.fetchone.side_effect = [self.identity, (0,)]
        self.bodies["winner"] = b'{"h":[]}'
        with self.assertRaisesRegex(ValueError, "artifact integrity check failed"):
            self.run_confirmation()
        self.commit.executemany.assert_not_called()
