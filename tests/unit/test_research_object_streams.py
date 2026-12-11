import asyncio
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from research.api.object_storage import MinioObjectStorage, ObjectRef, ObjectStorageError
from research.experiments.research_objects import FileReceipt, collect_sealed_stream, retain_sealed_file, stage_verified_file
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.numeric_model_revision import advise_numeric_revision


class Sink:
    def __init__(self):
        self.writes = []
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return None
    async def write(self, data):
        self.writes.append(data)


async def chunks(*values):
    for value in values:
        yield value


class BinaryChannels(TestCase):
    def test_guest_exact_input_and_output_cap(self):
        data = b"x" * 150000
        pin = FileReceipt(sha256(data).hexdigest(), len(data))
        sink = Sink()
        asyncio.run(stage_verified_file(sink, BytesIO(data), expected=pin, max_bytes=len(data)))
        self.assertEqual(b"".join(sink.writes), data)
        self.assertLessEqual(max(map(len, sink.writes)), 65536)
        for bad in (b"", data + b"!", data[:-1] + b"!"):
            with self.assertRaises(ValueError):
                asyncio.run(stage_verified_file(Sink(), BytesIO(bad), expected=pin, max_bytes=len(data)))
        out = BytesIO()
        self.assertEqual(asyncio.run(collect_sealed_stream(chunks(b"ab", b"c"), out, max_bytes=3)),
                         FileReceipt(sha256(b"abc").hexdigest(), 3))
        with self.assertRaises(ValueError):
            asyncio.run(collect_sealed_stream(chunks(b"ab", b"cd"), BytesIO(), max_bytes=3))

    def test_minio_exact_version_encryption_digest_and_transfer_cap(self):
        values = {"VersionId": "pinned", "ServerSideEncryption": "AES256"}
        received = []
        def read(**kwargs):
            received.append(kwargs)
            return values | {"Body": BytesIO(b"synthetic")}
        ref = ObjectRef("ar-sources", "approved-key", "pinned", sha256(b"synthetic").hexdigest(), 9)
        store = MinioObjectStorage(SimpleNamespace(get_object=read))
        with self.assertRaises(ObjectStorageError):
            store.copy_verified(ref, BytesIO(), max_bytes=8)
        self.assertEqual(received, [])
        sink = BytesIO()
        store.copy_verified(ref, sink, max_bytes=9)
        self.assertEqual(sink.getvalue(), b"synthetic")
        self.assertEqual(received[0]["VersionId"], "pinned")
        values["VersionId"] = "wrong"
        with self.assertRaises(ObjectStorageError):
            store.copy_verified(ref, BytesIO(), max_bytes=9)
        values["VersionId"], values["ServerSideEncryption"] = "pinned", "wrong"
        with self.assertRaises(ObjectStorageError):
            store.copy_verified(ref, BytesIO(), max_bytes=9)

    def test_no_upload_when_sealed_spool_differs_from_receipt(self):
        store = SimpleNamespace(put_stream=lambda *args, **kwargs: self.fail("must not upload"))
        scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        receipt = FileReceipt(sha256(b"abc").hexdigest(), 3)
        for bad in (b"abb", b"abcd"):
            with self.assertRaises(ValueError):
                retain_sealed_file(store, BytesIO(bad), scope=scope, attempt=uuid4(), channel="model", receipt=receipt)

    def test_checkpointed_numeric_revision_advice_with_fake_route(self):
        checkpoint = new_checkpointer()
        calls = []
        def advise(*args):
            calls.append(args)
            return {"action":"revise","rationale":"Try one smaller parameter value.","changes":{"length":2}}
        params = dict(thread_id="thread", comparison_id="pair", experiment_summary="Synthetic controlled workload.",
                      metrics={"baseline_mae": 1., "candidate_mae": 2.}, knobs={"length": [1, 2]},
                      current={"length": 1}, remaining_trials=1, route="configured-test", call=advise,
                      alive=lambda: True)
        self.assertEqual(advise_numeric_revision(checkpoint, **params).changes, {"length": 2})
        self.assertEqual(advise_numeric_revision(checkpoint, **params).changes, {"length": 2})
        self.assertEqual(len(calls), 1)

