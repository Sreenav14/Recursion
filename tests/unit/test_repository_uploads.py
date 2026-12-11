from contextlib import contextmanager
from io import BytesIO
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile

from research.api.object_storage import MemoryObjectStorage, sha256_hex
from research.campaigns.jobs import Job
from research.kernel import Scope
from research.persistence.repository_uploads import work_repository_intake


class RepositoryUploadWorkerTests(unittest.TestCase):
    @patch("research.persistence.repository_uploads.PostgresJobs")
    def test_only_current_fence_publishes_the_exact_snapshot(self, jobs):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("module.py", "raise RuntimeError('The archive must never run')")
        data = buffer.getvalue()
        digest = sha256_hex(data)
        store = MemoryObjectStorage()
        version = store.put("ar-artifacts", f"{scope.workspace_id}/{scope.project_id}/repository/{digest}", data)
        snapshot, actor = uuid4(), uuid4()
        queue = jobs.return_value
        queue._claim.return_value = Job(uuid4(), scope.project_id, "queue", "repository_intake", {
            "archive_sha256": digest, "version": version, "size": len(data), "snapshot_id": str(snapshot),
            "created_by": str(actor),
        }, fencing_token=8)
        cursor = Mock()

        @contextmanager
        def transaction():
            yield cursor

        queue._transaction.side_effect = transaction
        for current in (False, True):
            cursor.reset_mock()
            cursor.fetchone.side_effect = [("active",), (current,)]
            self.assertTrue(work_repository_intake(Mock(), scope, "worker", store))
            inserts = [call.args[1] for call in cursor.execute.call_args_list if "INSERT INTO ar.repository_snapshots" in call.args[0]]
            self.assertEqual(len(inserts), int(current))
            if current:
                self.assertEqual(inserts[0][2:5], (snapshot, actor, digest))
                self.assertEqual(inserts[0][7], version)
