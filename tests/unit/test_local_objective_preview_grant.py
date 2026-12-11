from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from research.development.objective_preview_grant import claim_preview_batch
from research.kernel import Scope


class LocalPreviewGrantTests(TestCase):
    def test_exact_owner_runtime_expiry_and_one_use_across_concurrent_claims(self):
        now = datetime.now(timezone.utc)
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        owner, grant_id = uuid4(), uuid4()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / ".local" / "qa" / "grant.json"
            path.parent.mkdir(parents=True)
            objectives = [f"Scope-only test case {index}" for index in range(6)]
            path.write_text(json.dumps({"id": str(grant_id), "workspace_id": str(scope.workspace_id),
                "project_id": str(scope.project_id), "owner_id": str(owner), "runtime_sha256": "a"*64,
                "approved_at": now.isoformat(), "expires_at": (now + timedelta(minutes=15)).isoformat(),
                "objectives": objectives}), encoding="utf-8")

            def claim(**changes):
                return claim_preview_batch(path, **({"scope": scope, "owner": owner,
                                                    "runtime_sha256": "a"*64, "now": now} | changes))

            for changes in ({"owner": uuid4()}, {"runtime_sha256": "b"*64}, {"now": now + timedelta(minutes=15)}):
                with self.assertRaises(PermissionError):
                    claim(**changes)

            def attempt(_):
                try:
                    return claim()
                except FileExistsError:
                    return None

            with ThreadPoolExecutor(4) as pool:
                claims = list(pool.map(attempt, range(4)))
            self.assertEqual([entry for entry in claims if entry], [(grant_id, tuple(objectives), now + timedelta(minutes=15))])
            with self.assertRaises(FileExistsError):
                claim()
