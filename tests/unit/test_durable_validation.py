import io
import json
import unittest
from contextlib import contextmanager
from hashlib import sha256
from unittest.mock import MagicMock, patch
from uuid import uuid4

from research.evaluation.metrics import Metrics
from research.evaluation.protocol_policy import RetrievalConstraints
from research.evaluation.registered_validation import _score_registered, score_pending_validation
from research.experiments.candidate import CandidateRanker
from research.experiments.config import CandidateConfig
from research.kernel import Scope
from research.persistence.validation_ranking import work_validation_ranking


class TestDurableValidation(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.campaign, self.baseline, self.candidate = (uuid4() for _ in range(3))

    def test_ranking_worker_writes_two_versioned_artifacts(self):
        commands = MagicMock()
        job = commands.jobs.claim.return_value
        job.id = uuid4()
        job.payload = {"campaign_id": str(self.campaign), "baseline_experiment_id": str(self.baseline),
                       "candidate_experiment_ids": [str(self.candidate)]}
        data = {"v": "orchid"}, {"doc": "orchid care"}, {
            self.baseline: CandidateConfig(), self.candidate: CandidateConfig(bm25_b=0)}, "local-bm25", RetrievalConstraints(), None
        with (
            patch("research.persistence.validation_ranking.PostgresCampaignCommands", return_value=commands),
            patch("research.persistence.validation_ranking._read_inputs", return_value=data),
            patch("research.persistence.validation_ranking.store_versioned_json", return_value="v1") as storage,
            patch("research.persistence.validation_ranking._register") as register,
        ):
            self.assertTrue(work_validation_ranking(
                object(), object(), scope=self.scope, ranker=CandidateRanker(), owner="worker"))
        self.assertEqual(storage.call_count, 2)
        self.assertEqual(json.loads(storage.call_args.args[-1]), {"v": ["doc"]})
        self.assertEqual([row.experiment for row in register.call_args.args[3]], [self.baseline, self.candidate])

    def test_fence_lost_during_ranking_prevents_artifact_upload(self):
        commands = MagicMock()
        job = commands.jobs.claim.return_value
        job.id = uuid4()
        job.payload = {"campaign_id": str(self.campaign), "baseline_experiment_id": str(self.baseline),
                       "candidate_experiment_ids": [str(self.candidate)]}
        commands.jobs.heartbeat.side_effect = [True, True, False]
        ranker = MagicMock(backend="opensearch-bm25", return_value={"query": ["doc"]})
        data = ({"query": "orchid"}, {"doc": "orchid care"}, {self.baseline: CandidateConfig()},
                "opensearch-bm25", RetrievalConstraints(), None)
        with (
            patch("research.persistence.validation_ranking.PostgresCampaignCommands", return_value=commands),
            patch("research.persistence.validation_ranking._read_inputs", return_value=data),
            patch("research.persistence.validation_ranking.store_versioned_json") as storage,
            patch("research.persistence.validation_ranking._register") as register,
        ):
            self.assertTrue(work_validation_ranking(None, None, scope=self.scope, ranker=ranker, owner="worker"))
        ranker.assert_called_once()
        storage.assert_not_called()
        register.assert_not_called()

    def test_evaluator_registers_aggregate_metrics_once(self):
        body = b'{"v":["doc"]}'
        s3 = MagicMock()
        s3.get_object.return_value = {
            "Body": io.BytesIO(body), "VersionId": "v1", "ServerSideEncryption": "AES256",
        }
        cursor = MagicMock()
        cursor.fetchone.return_value = (uuid4(),)

        @contextmanager
        def transaction(*args):
            yield cursor

        row = (self.campaign, self.baseline, uuid4(), uuid4(), uuid4(), "split-digest",
               "rankings", "v1", sha256(body).hexdigest(), len(body))
        with (
            patch("research.evaluation.registered_validation.evaluator_cursor", transaction),
            patch("research.evaluation.registered_validation.score_private_validation", return_value=Metrics(1, 1, 1)),
        ):
            _score_registered(object(), s3, self.scope, row)
        self.assertIn("ON CONFLICT", cursor.execute.call_args.args[0])
        inserted = cursor.executemany.call_args.args[1]
        self.assertEqual([entry[-3:] for entry in inserted], [("recall_at_10", 1, 1), ("mrr_at_10", 1, 1)])

        s3.get_object.return_value["Body"] = io.BytesIO(body)
        with (
            patch("research.evaluation.registered_validation.evaluator_cursor", transaction),
            patch("research.evaluation.registered_validation.score_private_validation", return_value=Metrics(1, 1, 1)),
        ):
            _score_registered(object(), s3, self.scope, (*row, {"minimum_queries": 2}))
        _, passed, results = cursor.execute.call_args.args[1][-3:]
        self.assertFalse(passed)
        self.assertEqual(json.loads(results), {"minimum_queries": {"required": 2, "observed": 1, "passed": False}})

    def test_missing_artifact_finishes_failed_without_attempting_storage(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            (self.campaign, self.baseline, uuid4(), uuid4(), uuid4(), "digest", None, None, None, None),
            ("leased", 1),
        ]
        cursor.rowcount = 1

        @contextmanager
        def transaction(*args):
            yield cursor

        s3 = MagicMock()
        with patch("research.evaluation.registered_validation.evaluator_cursor", transaction):
            self.assertTrue(score_pending_validation(None, s3, scope=self.scope))
        s3.get_object.assert_not_called()
        self.assertEqual(cursor.execute.call_args.args[1][:2], ("failed", "invalid_input"))
        self.assertIn("AND token = %s", cursor.execute.call_args.args[0])

    def test_transient_storage_error_retries_until_attempt_budget_exhausted(self):
        for number, expected in ((1, "retry"), (3, "failed")):
            cursor = MagicMock()
            cursor.fetchone.side_effect = [
                (self.campaign, self.baseline, uuid4(), uuid4(), uuid4(), "digest", "key", "version", "hash", 50),
                ("leased", number),
            ]
            cursor.rowcount = 1

            @contextmanager
            def transaction(*args):
                yield cursor

            s3 = MagicMock()
            s3.get_object.side_effect = TimeoutError("private transport error")
            with patch("research.evaluation.registered_validation.evaluator_cursor", transaction):
                self.assertTrue(score_pending_validation(None, s3, scope=self.scope))
            self.assertEqual(cursor.execute.call_args.args[1][:3],
                             (expected, "storage_unavailable", 15 * 2 ** (number - 1)))
