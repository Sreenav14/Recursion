from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from research.evaluation.confirmation_worker import work_confirmation
from research.kernel import Scope


class TestConfirmationWorker(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.job, self.campaign = uuid4(), uuid4()
        self.cursor = MagicMock()

    def work(self, scorer):
        @contextmanager
        def scoped(*args):
            yield self.cursor

        with (
            patch("research.evaluation.confirmation_worker.evaluator_cursor", scoped),
            patch("research.evaluation.confirmation_worker.confirm_private_campaign", scorer),
        ):
            return work_confirmation(object(), object(), scope=self.scope, worker_id="worker")

    def test_acknowledges_results_only_after_scoring_under_current_fence(self):
        self.cursor.fetchone.side_effect = [(self.job, self.campaign, 4), (True,), (True,), (True,)]

        def scorer(connection, s3, *, scope, campaign_id, check_lease, keep_lease):
            self.assertEqual((scope, campaign_id), (self.scope, self.campaign))
            keep_lease()
            check_lease(self.cursor)

        self.assertTrue(self.work(scorer))
        queued, preflight, renew, finish = self.cursor.execute.call_args_list
        self.assertIn("claim_confirmation_job", queued.args[0])
        self.assertIn("renew_confirmation_job", renew.args[0])
        self.assertEqual(renew.args[1][-3:], (self.job, "worker", 4))
        self.assertEqual(preflight, renew)
        self.assertIn("finish_confirmation_job", finish.args[0])
        self.assertTrue(finish.args[1][-1])

    def test_lost_lease_cannot_acknowledge_results(self):
        self.cursor.fetchone.side_effect = [(self.job, self.campaign, 4), (False,)]
        self.assertTrue(self.work(lambda *args, **kwargs: kwargs["check_lease"](self.cursor)))
        self.assertEqual(self.cursor.execute.call_count, 2)

    def test_invalid_inputs_fail_the_job_and_storage_failure_leaves_it_recoverable(self):
        self.cursor.fetchone.side_effect = [(self.job, self.campaign, 4), (True,)]
        self.assertTrue(self.work(MagicMock(side_effect=ValueError("invalid"))))
        self.assertIs(self.cursor.execute.call_args.args[1][-1], False)
        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [(self.job, self.campaign, 5)]
        self.assertTrue(self.work(MagicMock(side_effect=OSError("storage unavailable"))))
        self.assertEqual(self.cursor.execute.call_count, 1)
