"""Exercise the native runner with a fake lease transport and guest runtime."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from research.experiments.restricted_candidate import RestrictedCandidateApproval
from research.experiments.restricted_decision import decision_packet
from research.experiments.restricted_worker import RestrictedCleanupIncomplete, process_restricted_claim
from research.experiments.sandbox import ExecutionReceipt, Output
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope
from workers.execution import sandbox_fixtures


def manifest(expression):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py", "files": [{"path": "decision.py", "kind": "source", "content": expression}],
        "metric": "Correct decisions", "baseline": "Fixed threshold",
        "acceptance_criterion": "Improve correctness", "representative_inputs": "Two synthetic cases",
    }).manifest()


class RestrictedNativeWorkerTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = [{"stock": 2}, {"stock": 4}]
        self.baseline = manifest("stock < 5")
        self.candidate = manifest("stock < 3")
        features = ("stock",)
        self.approval = RestrictedCandidateApproval(
            Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(), uuid4(),
            self.baseline["version_sha256"], self.candidate["version_sha256"], features,
            sha256(decision_packet(features, self.rows)).hexdigest(), "runtime", "image",
        )
        self.store = Mock(scope=self.approval.scope)
        self.store.execution_active.return_value = True
        self.store.finish_execution.return_value = True
        self.provider = AsyncMock()
        self.receipt = ExecutionReceipt("runtime", "image", 0, Output.capture(b"1\n0\n"), Output.capture(b""),
                                        Output.capture(b"proof"), None, None, None)
        self.provider.run_restricted_workspace.return_value = self.receipt
        self.deadline = datetime.now(timezone.utc) + timedelta(minutes=1)
        self.job_id = uuid4()

    async def process(self, **overrides):
        options = dict(owner="native-test", job_id=self.job_id, fence=2, deadline=self.deadline,
                       approval=self.approval, baseline=self.baseline, candidate=self.candidate, rows=self.rows,
                       resources_available=lambda: True)
        return await process_restricted_claim(self.store, self.provider, **(options | overrides))

    async def test_settlement_occurs_only_after_both_teardowns(self):
        def finish(*_args, **_kwargs):
            self.assertEqual([c.args[0] for c in self.provider.destroy.await_args_list], [
                self.approval.attempt_id("baseline"), self.approval.attempt_id("candidate")])
            return True

        self.store.finish_execution.side_effect = finish
        self.assertTrue(await self.process())
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 2)
        self.store.finish_execution.assert_called_once_with(self.job_id, "native-test", 2,
            receipts={"baseline": self.receipt.serialize(), "candidate": self.receipt.serialize()}, error=None)

    async def test_second_boot_rechecks_resources(self):
        checks = iter((True, False))
        await self.process(resources_available=lambda: next(checks))
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 1)
        self.store.finish_execution.assert_called_once_with(self.job_id, "native-test", 2,
            receipts=None, error="resources_unavailable")

    async def test_object_pair_interrupt_cleans_both_attempts_before_fenced_handoff(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def held_object_operation(active):
            self.assertTrue(active())
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        def handoff(receipts, error):
            self.assertTrue(cancelled.is_set())
            self.assertEqual([call.args[0] for call in self.provider.destroy.await_args_list],
                             [self.approval.attempt_id(lane) for lane in ("baseline", "candidate")])
            self.assertIsNone(receipts)
            self.assertEqual(error, "worker_interrupted")
            return True

        publish = Mock(side_effect=handoff)
        with patch("research.experiments.restricted_worker.POLL_SECONDS", 0.001):
            task = asyncio.create_task(self.process(operation_factory=held_object_operation, finish_result=publish))
            await asyncio.wait_for(started.wait(), timeout=1)
            self.store.execution_active.return_value = False
            self.assertTrue(await asyncio.wait_for(task, timeout=1))
        publish.assert_called_once()
        self.store.finish_execution.assert_not_called()
        self.provider.run_restricted_workspace.assert_not_awaited()

    async def test_lost_lease_interrupts_active_guest_and_forbids_result(self):
        async def running(*_args, **_kwargs):
            self.store.execution_active.return_value = False
            await asyncio.Future()

        self.provider.run_restricted_workspace.side_effect = running
        with patch("research.experiments.restricted_worker.POLL_SECONDS", 0.001):
            await asyncio.wait_for(self.process(), timeout=1)
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 1)
        self.assertEqual(self.provider.destroy.await_count, 2)
        self.store.finish_execution.assert_called_once_with(self.job_id, "native-test", 2,
            receipts=None, error="worker_interrupted")

    async def test_recovered_attempt_cleans_both_ids_without_dispatch(self):
        self.assertTrue(await self.process(recovering=True))
        self.provider.run_restricted_workspace.assert_not_awaited()
        self.assertEqual([item.args[0] for item in self.provider.destroy.await_args_list], [
            self.approval.attempt_id("baseline"), self.approval.attempt_id("candidate")])
        self.store.finish_execution.assert_called_once_with(
            self.job_id, "native-test", 2, receipts=None, error="worker_interrupted",
        )

    async def test_worker_cancellation_cleans_both_ids_without_settling(self):
        executing = asyncio.Event()

        async def wait_for_cancel(*_args, **_kwargs):
            executing.set()
            await asyncio.Future()

        self.provider.run_restricted_workspace.side_effect = wait_for_cancel
        task = asyncio.create_task(self.process())
        try:
            await asyncio.wait_for(executing.wait(), timeout=1)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 1)
        self.assertEqual([item.args[0] for item in self.provider.destroy.await_args_list], [
            self.approval.attempt_id("baseline"), self.approval.attempt_id("candidate")])
        self.store.finish_execution.assert_not_called()



    async def test_unverified_cleanup_cannot_be_settled(self):
        self.provider.destroy.side_effect = (RuntimeError("not cleaned"), None)
        with self.assertRaises(RestrictedCleanupIncomplete):
            await self.process()
        self.assertEqual(self.provider.destroy.await_count, 2)
        self.store.finish_execution.assert_not_called()

    async def test_windows_denial_exposes_only_stable_code(self):
        self.provider.run_restricted_workspace.side_effect = RuntimeError("private-host-path (OS error 5)")
        with self.assertLogs("research.experiments.restricted_worker") as log:
            await self.process()
        self.assertNotIn("private-host-path", " ".join(log.output))
        self.store.finish_execution.assert_called_once_with(self.job_id, "native-test", 2,
            receipts=None, error="windows_access_denied")

    async def test_object_only_cleanup_retries_without_dispatch_and_respects_fencing(self):
        def claim(fence):
            return {
                "id": str(self.job_id), "fence": fence,
                "plan_id": str(self.approval.plan_id),
                "comparison_id": str(self.approval.evaluation_id),
                "execution_profile": "research-python-v2",
            }

        class ObjectOnlyTransport:
            scope = self.approval.scope
            claim_execution_cleanup = Mock(side_effect=[claim(7), claim(8), claim(9)])
            execution_cleanup_active = Mock(side_effect=[True, True, True, False, True, True])
            finish_execution_cleanup = Mock()
            claim_execution = Mock()
            handoff_results = Mock()

        store = ObjectOnlyTransport()
        runtime_idle = AsyncMock(return_value=False)
        options = dict(object_only=True, objects=store, object_store=Mock(),
                       object_readiness=AsyncMock(), object_image_ref="approved-test-digest")
        self.provider.destroy.side_effect = [RuntimeError("transient"), None, None, None, None]
        object_readiness = options["object_readiness"]
        with self.assertLogs(level="WARNING"):
            self.assertTrue(await sandbox_fixtures.run_restricted_once(
                store, self.provider, Path("unused"), "native-test", runtime_idle, **options,
            ))
        store.finish_execution_cleanup.assert_called_once_with(
            self.job_id, "native-test", 7, destroyed=False,
        )
        self.assertTrue(await sandbox_fixtures.run_restricted_once(
            store, self.provider, Path("unused"), "native-test", runtime_idle, **options,
        ))
        self.assertEqual(store.finish_execution_cleanup.call_count, 1)
        self.assertTrue(await sandbox_fixtures.run_restricted_once(
            store, self.provider, Path("unused"), "native-test", runtime_idle, **options,
        ))
        store.finish_execution_cleanup.assert_called_with(self.job_id, "native-test", 9, destroyed=True)
        self.assertEqual(store.finish_execution_cleanup.call_count, 2)
        self.assertEqual([call.args for call in object_readiness.publish.await_args_list], [(False,)] * 3)
        approval = RestrictedCandidateApproval(
            store.scope, self.approval.plan_id, self.approval.evaluation_id,
            "", "", (), "", "", "", claim(7)["execution_profile"],
        )
        baseline, candidate = (approval.attempt_id(lane) for lane in ("baseline", "candidate"))
        self.assertEqual([c.args[0] for c in self.provider.destroy.await_args_list],
                         [baseline, candidate, baseline, baseline, candidate])
        runtime_idle.assert_not_awaited()
        store.claim_execution.assert_not_called()
        store.handoff_results.assert_not_called()
        self.provider.run_restricted_workspace.assert_not_awaited()

    async def test_object_only_busy_runner_revokes_scoped_readiness_without_claiming(self):
        class BusyTransport:
            scope = self.approval.scope
            native_busy = Mock(return_value=True)
            claim_execution = Mock()

        store = BusyTransport()
        readiness = AsyncMock()
        runtime_idle = AsyncMock()
        self.assertFalse(await sandbox_fixtures.run_restricted_once(
            store, self.provider, Path("unused"), "native-test", runtime_idle, object_only=True,
            objects=store, object_store=Mock(), object_readiness=readiness, object_image_ref="approved-test-digest",
        ))
        readiness.publish.assert_awaited_once_with(False)
        store.claim_execution.assert_not_called()
        runtime_idle.assert_not_awaited()
        self.provider.run_restricted_workspace.assert_not_awaited()

    async def test_opt_in_transport_bridge_does_not_claim_nonidle_runtime(self):
        with patch.object(sandbox_fixtures, "resources_available", return_value=True):
            self.assertFalse(await sandbox_fixtures.run_restricted_once(
                self.store, self.provider, Path("unused"), "native-test", AsyncMock(return_value=False)))
        self.store.claim_execution.assert_not_called()

    async def test_opt_in_transport_bridge_consumes_exact_scoped_claim(self):
        claim = {"id": str(self.job_id), "fence": 2, "plan_id": str(self.approval.plan_id),
                 "comparison_id": str(self.approval.evaluation_id), "deadline": self.deadline.isoformat(),
                 "rows": self.rows, "feature_names": list(self.approval.feature_names),
                 "input_sha256": self.approval.input_sha256, "runtime_version": "runtime", "image_digest": "image",
                 "baseline_version": self.approval.baseline_version, "candidate_version": self.approval.candidate_version,
                 "baseline": self.baseline, "candidate": self.candidate}
        self.store.claim_execution.return_value = claim
        readiness = AsyncMock()

        async def record_activity(*_args, **_kwargs):
            readiness.publish.assert_awaited_with(False)
            return self.receipt

        readiness.publish.return_value = True
        self.provider.run_restricted_workspace.side_effect = record_activity
        with patch.object(sandbox_fixtures, "resources_available", return_value=True):
            self.assertTrue(await sandbox_fixtures.run_restricted_once(
                self.store, self.provider, Path("unused"), "native-test", AsyncMock(return_value=True),
                readiness=readiness))
        self.store.claim_execution.assert_called_once_with("native-test", lease_seconds=600)
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 2)

    async def test_worker_does_not_claim_if_readiness_write_fails(self):
        readiness = AsyncMock()
        readiness.publish.return_value = False
        with patch.object(sandbox_fixtures, "resources_available", return_value=True):
            self.assertFalse(await sandbox_fixtures.run_restricted_once(
                self.store, self.provider, Path("unused"), "native-test", AsyncMock(return_value=True),
                readiness=readiness))
        readiness.publish.assert_awaited_once_with(True)
        self.store.claim_execution.assert_not_called()
        self.provider.run_restricted_workspace.assert_not_awaited()


class NativeSlotTests(TestCase):
    def test_exclusive_claim_will_not_take_slot_from_fixture(self):
        held = {1}

        @contextmanager
        def native_slot(_home, index):
            if index in held:
                raise sandbox_fixtures.SlotBusy
            held.add(index)
            try:
                yield
            finally:
                held.remove(index)

        with patch.object(sandbox_fixtures, "native_slot", native_slot):
            self.assertIsNone(sandbox_fixtures.claim_native_slot(Path("unused"), 1, exclusive=True))
            self.assertEqual(held, {1})
            held.clear()
            with sandbox_fixtures.claim_native_slot(Path("unused"), 1, exclusive=True):
                self.assertEqual(held, {0, 1, 2, 3})
                self.assertIsNone(sandbox_fixtures.claim_native_slot(Path("unused"), 4))
            self.assertFalse(held)


class NativeReadinessTests(IsolatedAsyncioTestCase):
    async def test_heartbeat_renews_at_five_seconds_and_revokes_when_busy(self):
        clock = [0]
        store = Mock()
        store.record_readiness.return_value = True
        heartbeat = sandbox_fixtures.NativeReadiness(store, now=lambda: clock[0])
        self.assertTrue(await heartbeat.publish(True))
        clock[0] = 4
        self.assertTrue(await heartbeat.publish(True))
        self.assertEqual(store.record_readiness.call_count, 1)
        clock[0] = 5
        self.assertTrue(await heartbeat.publish(True))
        self.assertEqual(store.record_readiness.call_count, 2)
        self.assertTrue(await heartbeat.publish(False))
        store.record_readiness.assert_called_with(evaluating=False, ready=False)
        clock[0] = 41
        self.assertTrue(await heartbeat.publish(False))
        self.assertEqual(store.record_readiness.call_count, 3)

    async def test_failed_publication_is_not_ready_and_retry_is_throttled(self):
        clock = [0]
        store = Mock()
        store.record_readiness.return_value = False
        heartbeat = sandbox_fixtures.NativeReadiness(store, now=lambda: clock[0])
        self.assertFalse(await heartbeat.publish(True))
        clock[0] = 1
        self.assertFalse(await heartbeat.publish(True))
        self.assertEqual(store.record_readiness.call_count, 1)
        clock[0] = 5
        store.record_readiness.return_value = True
        self.assertTrue(await heartbeat.publish(True))
        self.assertEqual(store.record_readiness.call_count, 2)
