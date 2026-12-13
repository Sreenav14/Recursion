"""Queue availability is not evidence of a successful numeric import."""

from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from research.api.object_storage import ObjectStorageError
from research.development.scoped_lab_python import development_import_tick
from research.evaluation.numeric_dataset_registration import ScopedDevelopmentPublisher
from research.evaluation.private_import import process_queued_import
from research.kernel import Scope


def _check_numeric_registration(failure=None):
    scope = Scope(workspace_id=uuid4(), project_id=uuid4())
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.rowcount = 1
    body = json.dumps({
        "source": {"origin": "synthetic", "reference": "unit fixture", "license": "CC0-1.0",
                   "source_sha256": "a" * 64},
        "feature_schema": {"value": "number"},
        "features": [{"value": 1}],
        "development_cases": [{"sample_id": "sample", "target": 2}],
    }).encode()
    row = (uuid4(), None, uuid4(), "numeric", body, 0, {"source_sha256": sha256(body).hexdigest()})
    cursor.fetchone.side_effect = [(False,), row, (False,), ("active",), None, None, (1,), (True,)]
    features, cases, staging = Mock(), Mock(), Mock()
    features.put_stream.return_value = "feature-v1"
    cases.put_stream.return_value = "case-v1"
    if failure == "write":
        cases.put_stream.side_effect = ObjectStorageError("failed case write")
    elif failure == "verify":
        cases.verify.side_effect = ObjectStorageError("failed version verification")
    publisher = ScopedDevelopmentPublisher(scope, features, cases, staging)
    observations = []

    def observe(verified):
        observations.append(verified)
        assert connection.transaction.return_value.__exit__.call_count == 2

    assert process_queued_import(connection, None, workspace_id=scope.workspace_id,
                                 project_id=scope.project_id, numeric_publisher=publisher,
                                 on_numeric_storage_outcome=observe)
    assert observations == [failure is None]
    sql = [call.args[0] for call in cursor.execute.call_args_list]
    if failure:
        assert staging.written.call_count == (1 if failure == "write" else 2)
        assert not staging.registered.called
        assert not any("status = 'ready'" in query for query in sql)
        assert not any("INSERT INTO ar.numeric_development_features" in query for query in sql)
    else:
        assert features.verify.called and cases.verify.called
        assert staging.registered.call_count == 2
        assert "INSERT INTO ar.numeric_development_features" in sql[-2]
        assert "status = 'ready'" in sql[-1]


def test_import_heartbeat_distinguishes_idle_and_recent_failed_write_without_storage_probe():
    scope = Scope(workspace_id=uuid4(), project_id=uuid4())
    stores = Mock(), Mock()
    for store in stores:
        store.service_ready.return_value = True
    config = {
        "RECURSION_ENABLE_NUMERIC_IMPORT": "1",
        "RECURSION_PYTHON_IMPORT_KEYS": json.dumps({
            f"{scope.workspace_id}/{scope.project_id}": {"feature-import": ["feature", "one"], "case-import": ["case", "two"]}}),
    }
    results = iter([None, False, None, True])

    def process(*args, on_numeric_storage_outcome, **kwargs):
        observed = next(results)
        if observed is not None:
            on_numeric_storage_outcome(observed)
        return observed is not None

    with patch("research.development.python_storage_live.hot_python_role_environment", return_value=None), \
         patch("research.development.python_commissioning.discover_regular_python_projects", return_value=[scope]), \
         patch("research.development.scoped_lab_python._scoped_store", side_effect=stores), \
         patch("research.evaluation.private_import.process_queued_import", side_effect=process), \
         patch("research.persistence.worker_health.WorkerHealth") as health:
        poll = development_import_tick(discover_connect=Mock(), importer_connect=MagicMock(),
                                       dsn="", environ=config)
        assert [poll(None) for _ in range(4)] == [False, True, False, True]
        assert [call.args for call in health.return_value.record.call_args_list] == [
            ("ready",), ("degraded",), ("degraded",), ("ready",)]
    for store in stores:
        assert not store.put_stream.called and not store.verify.called


class NumericImportHandoffTests(TestCase):
    def test_invalid_ranking_queue_row_fails_before_any_write_and_clears_protected_content(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        connection, publisher, observers = MagicMock(), Mock(), Mock()
        cursor = connection.cursor.return_value.__enter__.return_value
        body = json.dumps({
            "source": {"origin": "synthetic", "reference": "test", "license": "test",
                       "source_sha256": "a" * 64},
            "feature_schema": {"format": "ranking"}, "features": [{"question": "test"}],
            "development_cases": [{"sample_id": "test", "candidate_ids": ["first"],
                                   "target": {"unlisted-private-label": 1}}],
        }).encode()
        row = (uuid4(), None, uuid4(), "numeric", body, 0, {"source_sha256": sha256(body).hexdigest()})
        cursor.fetchone.side_effect = [(False,), row, (False,)]
        self.assertTrue(process_queued_import(connection, None, workspace_id=scope.workspace_id,
                                             project_id=scope.project_id, numeric_publisher=publisher,
                                             on_numeric_storage_outcome=observers))
        publisher.publish.assert_not_called()
        observers.assert_not_called()
        query, args = cursor.execute.call_args.args
        self.assertEqual(args[:2], ("failed", True))
        self.assertIn("THEN NULL ELSE content", query)
        self.assertIn("claim_token = %s", query)
        self.assertNotIn("unlisted-private-label", str(cursor.execute.call_args_list))

    def test_verified_numeric_import_commits(self):
        _check_numeric_registration()

    def test_partial_write_is_not_registered(self):
        _check_numeric_registration("write")

    def test_failed_version_verification_is_not_registered(self):
        _check_numeric_registration("verify")

    def test_idle_poll_does_not_mask_a_failed_storage_operation(self):
        test_import_heartbeat_distinguishes_idle_and_recent_failed_write_without_storage_probe()
