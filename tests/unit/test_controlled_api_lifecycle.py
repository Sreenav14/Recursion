"""Synthetic in-process API/dispatcher lifecycle; no database, broker or provider."""

from unittest.mock import patch
from uuid import UUID, uuid4

from research.campaigns.worker_loop import CAMPAIGN_RUN, make_campaign_handler, make_campaign_reconciler, run_worker
from .test_api import ApiTestCase, _fixture_payload


class ControlledCampaignLifecycle(ApiTestCase):
    run_in_background = True

    def admit(self):
        cid = self.create_campaign()["id"]
        frozen = self.command(cid, "freeze", key="freeze-controlled", json=_fixture_payload())
        self.assertEqual(frozen.status_code, 202)
        version = frozen.json()["row_version"]
        # Capture only the normal background delivery seam; all API/state/queue
        # operations below use real in-process product implementations.
        with patch("research.api.app.BackgroundTasks.add_task") as delivery:
            started = self.command(cid, "start", key="start-controlled", if_match=version)
            self.assertEqual(started.status_code, 202)
            self.assertEqual(started.json()["status"], "queued")
            replay = self.command(cid, "start", key="start-controlled", if_match=version)
            self.assertEqual(replay.json(), started.json())
            delivery.assert_called_once()
        callback, record = delivery.call_args.args
        return cid, started.json()["row_version"], callback, record

    def test_admitted_campaign_cancelled_before_late_delivery_never_publishes(self):
        cid, version, callback, record = self.admit()
        cancelled = self.command(cid, "cancel", key="cancel-controlled", if_match=version)
        self.assertEqual(cancelled.status_code, 202)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual(self.command(cid, "cancel", key="cancel-controlled", if_match=version).json(),
                         cancelled.json())
        callback(record)
        callback(record)  # duplicate wakeup arrives after terminal cancellation
        report = self.client.get(f"{self.base}/campaigns/{cid}/report", headers=self.headers)
        self.assertEqual(report.status_code, 404)
        self.assertFalse(self.service.completed_attempts(UUID(cid), workspace_id=UUID(self.ws_id),
                                                         project_id=UUID(self.pr_id)))
        self.assertEqual(record.budget.reserved_micros, 0)

    def test_expired_claim_recovers_through_new_worker_and_late_delivery_is_idempotent(self):
        cid, _, callback, record = self.admit()
        queue = self.service.queue
        ws, pr = UUID(self.ws_id), UUID(self.pr_id)
        self.assertIsNone(queue.claim("other-project", [CAMPAIGN_RUN], now=1000,
                                      workspace_id=ws, project_id=uuid4()))
        stale = queue.claim("stale-worker", [CAMPAIGN_RUN], now=1000, lease_seconds=10,
                            workspace_id=ws, project_id=pr)
        self.assertIsNotNone(stale)
        stale_job_id, stale_fence = stale.id, stale.fencing_token
        self.assertIsNone(queue.claim("duplicate-wakeup", [CAMPAIGN_RUN], now=1001,
                                      workspace_id=ws, project_id=pr))
        read_time = lambda: 1011
        run_worker(queue, make_campaign_handler(self.service), worker_id="replacement-worker",
                   lease_seconds=10, poll_seconds=0, max_idle_cycles=1, now_fn=read_time,
                   sleep_fn=lambda _: None, reconciler=make_campaign_reconciler(queue, now_fn=read_time))
        self.assertFalse(queue.finish(stale_job_id, "stale-worker", stale_fence, "succeeded", now=1011))
        self.assertEqual(queue.get(stale_job_id).status, "succeeded")
        self.assertEqual(queue.get(stale_job_id).attempt_count, 2)
        before = self.client.get(f"{self.base}/campaigns/{cid}/report", headers=self.headers)
        self.assertEqual(before.status_code, 200)
        callback(record)
        callback(record)
        after = self.client.get(f"{self.base}/campaigns/{cid}/report", headers=self.headers)
        self.assertEqual(after.json(), before.json())
        events = self.service.events_for(UUID(cid), workspace_id=ws, project_id=pr)
        self.assertEqual(sum(event.event_type == "report.published" for event in events), 1)


    def test_pending_callback_does_not_hide_real_transition_error(self):
        from research.campaigns import InvalidTransition

        _, _, callback, record = self.admit()
        with patch.object(self.service, "run_campaign", side_effect=InvalidTransition("busy")):
            with self.assertRaisesRegex(InvalidTransition, "busy"):
                callback(record)

