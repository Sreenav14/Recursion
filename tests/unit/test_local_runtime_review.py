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
