"""Test ordering and stale-fence handling at the trusted fixture boundary."""

import asyncio
import hashlib
from io import BytesIO
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from research.experiments.sandbox import ExecutionReceipt, Output
from research.api.object_storage import MinioObjectStorage, ObjectStorageError
from research.experiments.sandbox_worker import process_lease
from research.evaluation.sandbox_fixture import verify_receipt
from research.kernel.research_contracts import SandboxReceipt
from research.persistence.sandbox_fixtures import Lease


class SandboxWorkerTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Mock()
        self.provider = Mock(run_fixture=AsyncMock(), destroy=AsyncMock())
        self.lease = Lease(uuid4(), 2, False)

    async def test_success_publishes_only_after_guest_disappears(self):
        output = Output.capture(b"fixture\n")
        self.provider.run_fixture.return_value = ExecutionReceipt("1", "image", 0, output, output, output, 10, 20, None)

        async def destroy(attempt_id):
            self.assertEqual(self.lease.id, attempt_id)
            self.store.finish.assert_not_called()

        self.provider.destroy.side_effect = destroy
        self.store.finish.return_value = True
        self.assertTrue(await process_lease(self.store, self.provider, self.lease))
        receipt = SandboxReceipt.model_validate(self.store.finish.call_args.kwargs["receipt"])
        self.assertEqual(receipt.artifact.sha256, output.sha256)
        self.assertIsNone(receipt.upper_used_bytes)

    async def test_cancellation_tears_down_entire_guest_without_receipt(self):
        self.store.active.side_effect = [True, True, False]
        interrupted = asyncio.Event()

        async def wait_for_cancellation(_):
            try:
                await asyncio.sleep(60)
            finally:
                interrupted.set()

        self.provider.run_fixture.side_effect = wait_for_cancellation
        await process_lease(self.store, self.provider, self.lease)
        self.assertTrue(interrupted.is_set())
        self.provider.destroy.assert_awaited_once_with(self.lease.id)
        self.assertIsNone(self.store.finish.call_args.kwargs["receipt"])

    async def test_failed_cleanup_preserves_lease_and_recovery_never_reexecutes(self):
        recovery = Lease(self.lease.id, 3, True)
        self.provider.destroy.side_effect = [RuntimeError("unavailable"), None]
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            await process_lease(self.store, self.provider, recovery)
        self.store.finish.assert_not_called()
        self.store.finish.return_value = False
        self.assertFalse(await process_lease(self.store, self.provider, Lease(recovery.id, 4, True)))
        self.provider.run_fixture.assert_not_awaited()
        self.assertEqual("worker_interrupted", self.store.finish.call_args.kwargs["error"])

    async def test_timeout_destroys_guest_before_recording_deadline(self):
        self.provider.run_fixture.side_effect = TimeoutError()

        async def destroy(_):
            self.store.finish.assert_not_called()

        self.provider.destroy.side_effect = destroy
        await process_lease(self.store, self.provider, self.lease)
        self.store.finish.assert_called_once_with(self.lease, receipt=None, error="deadline_exceeded")


class SandboxOutputTest(TestCase):
    def test_capture_rejects_oversized_and_keeps_exact_utf8_bytes(self):
        self.assertEqual(2, Output.capture("é".encode()).size_bytes)
        with self.assertRaisesRegex(ValueError, "exceeded"):
            Output.capture(b"a" * 4097)

    def test_independent_verification_rejects_wrong_content_even_with_a_valid_checksum(self):
        receipt = ExecutionReceipt("1", "image", 0, Output.capture(b"fixture stdout\n"),
                                   Output.capture(b"fixture stderr\n"), Output.capture(b"trusted fixture\n"), 10, 20, None)
        payload = receipt.serialize()
        passed, original_hash = verify_receipt(payload)
        self.assertTrue(passed)
        payload["artifact"] = vars(Output.capture(b"unrelated result\n"))
        passed, modified_hash = verify_receipt(payload)
        self.assertFalse(passed)
        self.assertNotEqual(original_hash, modified_hash)

    def test_retained_object_verifies_exact_version_and_rejects_corruption(self):
        data = b"x" * (256 * 1024)
        source = BytesIO(data)
        client = Mock()
        client.put_object.return_value = {"VersionId": "version-1", "ServerSideEncryption": "AES256"}
        client.get_object.side_effect = [
            {"VersionId": "version-1", "ServerSideEncryption": "AES256", "Body": BytesIO(contents)}
            for contents in (data, data + b"unexpected")
        ]
        storage = MinioObjectStorage(client)
        kwargs = {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        self.assertEqual("version-1", storage.put_stream("ar-artifacts", "test-fixture", source, **kwargs))
        self.assertIs(source, client.put_object.call_args.kwargs["Body"])
        self.assertEqual(len(data), client.put_object.call_args.kwargs["ContentLength"])
        client.get_object.assert_called_once_with(Bucket="ar-artifacts", Key="test-fixture", VersionId="version-1")
        with self.assertRaisesRegex(ObjectStorageError, "checksum and size"):
            storage.put_stream("ar-artifacts", "test-fixture", source, **kwargs)
