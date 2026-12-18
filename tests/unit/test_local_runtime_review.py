from contextlib import contextmanager
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID, uuid4

from research.development.local_runtime_review import REVIEWER, review_local_python_runtime
from research.development.primary_profile import REGULAR_WORKSPACE
from research.experiments.runtime_catalog import RuntimeManifest
from research.kernel import Scope


class LocalRuntimeReviewTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(UUID(REGULAR_WORKSPACE), uuid4())
        self.request = (uuid4(), "b" * 64)
        self.manifest = RuntimeManifest(
            image_ref="docker.io/library/python@sha256:" + "a" * 64, language="python", version="3.13.2",
            platform="linux/amd64", abi="cp313", adapter="research-python-v2", capabilities=("run",),
        )
        self.after = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.cached = Mock(return_value=True)
        self.approved, self.registered = self._patch("approved", {}), self._patch("register", True)
        self.events = []
        self.control, self.control_cursor = self._connection("control", (self.request,))
        self.review, self.review_cursor = self._connection("review", ((REVIEWER, True, True, True), (True,)))

    def _patch(self, name, value):
        started = patch("research.development.local_runtime_review.RuntimeCatalog." + name, return_value=value)
        self.addCleanup(started.stop)
        return started.start()

    def _connection(self, name, rows):
        conn, cursor = MagicMock(), MagicMock()
        cursor.fetchone.side_effect = rows
        cursor.execute.side_effect = lambda query, params=None: self.events.append((name, query, params))
        conn.__enter__.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cursor

        @contextmanager
        def transaction():
            yield
            self.events.append((name, "commit", None))

        conn.transaction.side_effect = transaction
        return Mock(return_value=conn), cursor

    def attempt(self, **kwargs):
        return review_local_python_runtime(**({
            "scope": self.scope, "after": self.after, "manifest": self.manifest,
            "control_connect": self.control, "review_connect": self.review, "cached": self.cached,
        } | kwargs))

    def test_control_registration_commits_before_independent_approval(self):
        self.assertTrue(self.attempt())
        self.assertEqual(self.events[-3:], [
            ("control", "commit", None),
            ("review", "SELECT ar.approve_local_python_runtime(%s,%s,%s,%s,%s)", (
                self.scope.workspace_id, self.scope.project_id, *self.request, self.manifest.digest,
            )),
            ("review", "commit", None),
        ])
        self.registered.assert_called_once_with(self.control_cursor, self.scope, self.manifest)
        self.cached.assert_called_once_with(self.manifest.image_ref)
        self.assertIn("v.requested_at>=%s", self.events[2][1])
        self.assertIn("supersedes_plan_id", self.events[2][1])
        self.assertEqual(self.events[2][2], (self.scope.workspace_id, self.scope.project_id, self.after))

    def test_missing_current_request_never_probes_or_registers_runtime(self):
        self.control_cursor.fetchone.side_effect = (None,)
        self.assertFalse(self.attempt())
        self.cached.assert_not_called()
        self.registered.assert_not_called()
        self.review_cursor.execute.assert_called_once()

    def test_approved_image_does_not_try_to_register_or_reapprove(self):
        self.approved.return_value = {self.manifest.digest: self.manifest}
        self.assertFalse(self.attempt())
        self.cached.assert_not_called()
        self.registered.assert_not_called()
        self.review_cursor.execute.assert_called_once()

    def test_missing_cache_does_not_register_or_approve(self):
        self.cached.return_value = False
        self.assertFalse(self.attempt())
        self.registered.assert_not_called()
        self.review_cursor.execute.assert_called_once()

    def test_missing_isolation_does_not_register_or_probe(self):
        self.review_cursor.fetchone.side_effect = ((REVIEWER, True, False, True),)
        with self.assertRaises(PermissionError):
            self.attempt()
        self.control.assert_not_called()
        self.cached.assert_not_called()
        self.registered.assert_not_called()

    def test_wrapper_failure_is_not_success(self):
        self.review_cursor.fetchone.side_effect = ((REVIEWER, True, True, True), (False,))
        self.assertFalse(self.attempt())
        self.registered.assert_called_once()

    def test_foreign_workspace_or_timezone_free_cutoff_is_rejected_before_db(self):
        for overrides in ({"scope": Scope.parse(uuid4(), uuid4())},
                          {"after": self.after.replace(tzinfo=None)}):
            with self.subTest(overrides=overrides), self.assertRaises(PermissionError):
                self.attempt(**overrides)
        self.review.assert_not_called()
        self.control.assert_not_called()

    def test_exact_scope_does_not_admit_sibling_projects(self):
        exact = Scope.parse(uuid4(), uuid4())
        sibling = Scope.parse(exact.workspace_id, uuid4())
        with self.assertRaises(PermissionError):
            self.attempt(scope=sibling, exact_scope=exact)
        self.review.assert_not_called()
        self.control.assert_not_called()

    def test_exact_scope_still_requires_independent_decision(self):
        exact = Scope.parse(uuid4(), uuid4())
        self.review_cursor.fetchone.side_effect = ((REVIEWER, True, True, True), (False,))
        self.assertFalse(self.attempt(scope=exact, exact_scope=exact))
        self.assertEqual(self.events[-2][2], (
            exact.workspace_id, exact.project_id, *self.request, self.manifest.digest,
        ))

    def test_exact_scope_rejects_non_reviewer_before_registration(self):
        exact = Scope.parse(uuid4(), uuid4())
        self.review_cursor.fetchone.side_effect = (("other_role", True, True, True),)
        with self.assertRaises(PermissionError):
            self.attempt(scope=exact, exact_scope=exact)
        self.control.assert_not_called()

    def test_exact_scope_without_current_revision_never_registers(self):
        exact = Scope.parse(uuid4(), uuid4())
        self.control_cursor.fetchone.side_effect = (None,)
        self.assertFalse(self.attempt(scope=exact, exact_scope=exact))
        self.registered.assert_not_called()

    def test_migration_retains_digest_and_current_request_guards(self):
        from pathlib import Path
        sql = (Path(__file__).resolve().parents[2] /
               "migrations/versions/0111_exact_runtime_project.py").read_text(encoding="utf8")
        for guard in ("MATCH FULL", "OR p IS DISTINCT FROM policy.additional_project_id",
                      "wanted IS DISTINCT FROM policy.runtime_sha256", "session_user IS DISTINCT FROM policy.approver",
                      "q.requested_at>=policy.requests_after", "newer.supersedes_plan_id",
                      "target IS DISTINCT FROM source", "(w,p,$3,plan_digest)"):
            self.assertIn(guard, sql)
        self.assertNotIn("GRANT", sql)

    def test_exact_project_rls_uses_bound_pair_and_preserves_legacy_restrictions(self):
        import re
        from pathlib import Path
        sql = (Path(__file__).resolve().parents[2] /
               "migrations/versions/0112_exact_runtime_rls.py").read_text(encoding="utf8")
        policies = re.findall(r"ALTER POLICY (\w+) ON ar\.(\w+) TO recursion_migrator(.*?);", sql, re.S)
        self.assertEqual({name for name, _, _ in policies}, {
            "local_runtime_review_revision_read", "local_runtime_review_revision_lock",
            "local_runtime_review_approval_read", "local_runtime_review_revocation_read",
            "local_runtime_review_approval_write",
        })
        for name, table, policy in policies:
            with self.subTest(name=name):
                # A sibling project or same project ID in a different workspace
                # cannot satisfy the conjunctive tuple equality.
                self.assertIn(f"(k.additional_workspace_id,k.additional_project_id)=({table}.workspace_id,{table}.project_id)", policy)
                self.assertIn(f"k.target_workspace_id={table}.workspace_id", policy)
                self.assertIn(f"k.runtime_sha256={table}.runtime_sha256", policy)
                self.assertIn("workspace_id=ar.workspace_context()", policy)
                if name.endswith("_write"):
                    self.assertIn("approved_by=session_user", policy)
                    self.assertIn("k.approver=session_user", policy)
                else:
                    self.assertIn(f"(k.source_workspace_id,k.source_project_id)=({table}.workspace_id,{table}.project_id)", policy)
                if name.endswith("_lock"):
                    self.assertIn("WITH CHECK (false)", policy)
        self.assertNotIn("GRANT", sql)
        self.assertNotIn("ar_runtime_approver", sql)
