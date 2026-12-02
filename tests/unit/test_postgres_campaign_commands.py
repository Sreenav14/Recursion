import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from research.campaigns.jobs import Job
from research.experiments.config import CandidateConfig
from research.kernel import Scope
from research.persistence.campaigns import CampaignRevisionMismatch, PostgresCampaignCommands


class TestPostgresCampaignCommands(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.campaign, self.baseline, self.candidate, self.protocol, self.job = (uuid4() for _ in range(5))
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.commands = PostgresCampaignCommands(lambda: self.connection, self.scope)

    def test_create_registers_baseline_and_candidates_before_queueing(self):
        self.cursor.fetchone.side_effect = [None, ("bm25-v1",)]
        with patch.object(self.commands, "_start") as start:
            campaign = self.commands.create_and_start(
                self.cursor, actor_id=uuid4(), idempotency_key="create", objective="compare",
                hypothesis="BM25", protocol_id=self.protocol, baseline=CandidateConfig(),
                candidates=[CandidateConfig(bm25_b=0)], budget_limit_micros=0)
        start.assert_called_once_with(self.cursor, campaign, 0)
        writes = [call.args[0] for call in self.cursor.execute.call_args_list]
        self.assertEqual(sum("INSERT INTO ar.experiments" in sql for sql in writes), 2)
        self.assertIn("baseline_experiment_id", writes[-1])

    def prepare_start(self):
        self.cursor.fetchone.side_effect = [
            ("draft", 7, self.baseline, self.protocol, 2), None, (1, [self.candidate], 2), (2,), (8, 4),
            (self.job,), (self.job, self.scope.project_id, f"campaign:{self.campaign}:run:7",
                          "campaign_run", {}, 0, 3, "queued", MagicMock(), None, None, 0, 0,
                          None, self.scope.workspace_id),
        ]

    def test_start_commits_one_scoped_transaction(self):
        self.prepare_start()
        receipt = self.commands.start(self.campaign, expected_revision=7)
        self.assertEqual((receipt.job_id, receipt.queued_revision), (self.job, 8))
        statements = [call.args[0] for call in self.cursor.execute.call_args_list]
        self.assertIn("FOR UPDATE", statements[1])
        self.assertIn("UPDATE ar.campaigns", statements[5])
        self.assertIn("INSERT INTO ar.campaign_events", statements[6])
        self.assertIn("ar.enqueue_job", statements[7])
        self.connection.transaction.assert_called_once()

    def test_retry_returns_original_job_after_claim(self):
        self.cursor.fetchone.side_effect = [("running", 10, self.baseline, self.protocol, 2), (self.job,)]
        receipt = self.commands.start(self.campaign, expected_revision=7)
        self.assertEqual((receipt.job_id, receipt.queued_revision), (self.job, 8))
        self.assertEqual(self.cursor.execute.call_count, 3)

    def test_other_stale_revision_has_no_side_effect(self):
        self.cursor.fetchone.side_effect = [("draft", 8, self.baseline, self.protocol, 2), None]
        with self.assertRaises(CampaignRevisionMismatch):
            self.commands.start(self.campaign, expected_revision=7)
        self.assertEqual(self.cursor.execute.call_count, 3)

    def test_enqueue_failure_rolls_back_transition_and_event(self):
        self.prepare_start()

        def execute(statement, args):
            if "ar.enqueue_job" in statement:
                raise RuntimeError("queue unavailable")

        self.cursor.execute.side_effect = execute
        with self.assertRaisesRegex(RuntimeError, "queue unavailable"):
            self.commands.start(self.campaign, expected_revision=7)
        transaction = self.connection.transaction.return_value
        self.assertIs(transaction.__exit__.call_args.args[0], RuntimeError)

    def test_worker_begin_rejects_stale_fence(self):
        job = Job(self.job, self.scope.project_id, "run", "campaign.run", {},
                  workspace_id=self.scope.workspace_id, lease_owner="worker", fencing_token=2)
        self.cursor.fetchone.side_effect = [(self.campaign, "queued"), (False,)]
        self.assertFalse(self.commands.begin(job))
        self.assertEqual(self.cursor.execute.call_count, 3)

    def test_worker_begin_records_started_once(self):
        job = Job(self.job, self.scope.project_id, "run", "campaign.run", {},
                  workspace_id=self.scope.workspace_id, lease_owner="worker", fencing_token=2)
        self.cursor.fetchone.side_effect = [
            (self.campaign, "queued"), (True,), (9, 5), (self.campaign, "running"), (True,),
        ]
        self.assertTrue(self.commands.begin(job))
        self.assertTrue(self.commands.begin(job))
        events = [call for call in self.cursor.execute.call_args_list if "INSERT INTO ar.campaign_events" in call.args[0]]
        self.assertEqual(len(events), 1)
        self.assertIn("campaign.started", events[0].args[1])
