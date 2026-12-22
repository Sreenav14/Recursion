"""Inject failures at the broker/transaction boundary without live services."""

from threading import Event
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from research.kernel import Scope
from research.persistence.research_notifications import publish_research_initiation, wake_research_worker
from research.persistence.research_runs import run_fixture_job


class ResearchNotificationRecoveryTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.ids = self.scope.workspace_id, self.scope.project_id
        self.event, self.plan = uuid4(), uuid4()
        self.connect = MagicMock()
        connection = self.connect.return_value.__enter__.return_value
        self.cursor = connection.cursor.return_value.__enter__.return_value

    def test_broker_outage_reschedules_event_without_blocking_durable_poll(self):
        self.cursor.fetchone.side_effect = [
            (self.event, self.plan, 1, 7, 1),  # Outbox lease.
            ("active",), None, None,  # Active project, no paused run, empty queue.
            (self.event, self.plan, 1, 8, 2),  # Retry after backoff.
        ]
        broker = Mock(side_effect=[TimeoutError(), None])
        publish_research_initiation(self.connect, self.scope, "first", broker)
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         ("pending", 2.0, "pending", *self.ids, self.event, "first", 7))

        # No Kafka notification arrived. The regular sweep still reconciles and
        # asks PostgreSQL for a job rather than treating the event as a job.
        self.cursor.execute.reset_mock()
        self.assertFalse(run_fixture_job(self.connect, self.scope, "worker", "investigation"))
        statements = self.cursor.execute.call_args_list
        sql = " ".join(call.args[0] for call in statements)
        self.assertLess(sql.index("ar.expire_research_work"), sql.index("ar.requeue_repository_fixture_jobs"))
        self.assertLess(sql.index("ar.requeue_repository_fixture_jobs"), sql.index("ar.claim_job"))
        self.assertEqual(statements[-1].args[1], (*self.ids, ["repository_fixture_investigation"], "worker", 60))

        publish_research_initiation(self.connect, self.scope, "second", broker)
        self.assertEqual(broker.call_args_list[0], broker.call_args_list[1])
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         ("published", 4.0, "published", *self.ids, self.event, "second", 8))

    def test_publication_receipt_requires_fenced_postcommit_and_broker_ack(self):
        for affected, outage, committed in ((1, False, True), (0, False, False), (1, True, False)):
            with self.subTest(affected=affected, outage=outage), patch("builtins.print") as emit:
                self.cursor.fetchone.side_effect = [(self.event, self.plan, 3, 11, 1)]
                self.cursor.rowcount = affected
                publish_research_initiation(self.connect, self.scope, "worker", Mock(
                    side_effect=TimeoutError() if outage else None))
                if committed:
                    emit.assert_called_once_with(
                        f"Kafka research publication settled: event={self.event} plan={self.plan} revision=3",
                        flush=True)
                else:
                    emit.assert_not_called()

    def test_publication_receipt_is_withheld_when_settlement_commit_fails(self):
        self.cursor.fetchone.side_effect = [(self.event, self.plan, 3, 11, 1)]
        self.cursor.rowcount = 1
        connection = self.connect.return_value.__enter__.return_value
        # Commit the lease, then fail as the fenced settlement transaction exits.
        connection.transaction.return_value.__exit__.side_effect = [
            False, ConnectionError("settlement commit failed"),
        ]
        broker = Mock()
        with patch("builtins.print") as emit:
            with self.assertRaisesRegex(ConnectionError, "settlement commit failed"):
                publish_research_initiation(self.connect, self.scope, "worker", broker)
            emit.assert_not_called()
        broker.assert_called_once()
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         ("published", 2.0, "published", *self.ids, self.event, "worker", 11))

    def test_worker_claim_receipt_only_after_commit_without_payload(self):
        job = Mock(id=uuid4(), attempt_count=2, fencing_token=7, payload={})
        connection = self.connect.return_value.__enter__.return_value
        for committed, sink_error in ((False, None), (True, None), (True, BrokenPipeError())):
            with self.subTest(committed=committed, sink_error=sink_error), patch("builtins.print", side_effect=sink_error) as emit, patch(
                    "research.persistence.jobs.PostgresJobs._claim", return_value=job):
                self.cursor.fetchone.side_effect = [("active",), None, RuntimeError("after claim")]
                connection.transaction.return_value.__exit__.side_effect = (
                    [False, False] if committed else [ConnectionError("claim commit failed")])
                with self.assertRaisesRegex((RuntimeError, ConnectionError),
                                            "after claim" if committed else "claim commit failed"):
                    run_fixture_job(self.connect, self.scope, "worker", "investigation")
                if committed:
                    emit.assert_called_once_with(
                        f"Research worker lease committed: workspace={self.ids[0]} project={self.ids[1]} "
                        f"job={job.id} attempt=2 fence=7", flush=True)
                else:
                    emit.assert_not_called()

    def test_lost_database_ack_republishes_identical_event_under_new_fence(self):
        self.cursor.fetchone.side_effect = [(self.event, self.plan, 3, 11, 1),
                                           (self.event, self.plan, 3, 12, 2)]
        wakeup = Event()
        deliveries = []

        def broker(key, payload):
            deliveries.append((key, payload))
            self.assertTrue(wake_research_worker(key.encode(), payload, self.scope.workspace_id, wakeup))

        def fail_ack(sql, params):
            if params[0] == "published":
                raise ConnectionError("database unavailable after send")

        self.cursor.execute.side_effect = fail_ack
        with self.assertRaises(ConnectionError):
            publish_research_initiation(self.connect, self.scope, "first", broker)
        self.cursor.execute.side_effect = None
        publish_research_initiation(self.connect, self.scope, "replacement", broker)
        self.assertTrue(wakeup.is_set())
        self.assertEqual(deliveries[0], deliveries[1])
        self.assertEqual(deliveries[0][0], str(self.event))
        self.assertEqual(self.cursor.execute.call_args.args[1][-2:], ("replacement", 12))
        self.assertFalse(any("ar.claim_job" in call.args[0] for call in self.cursor.execute.call_args_list))
