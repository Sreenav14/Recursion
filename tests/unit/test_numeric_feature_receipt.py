"""No live database or storage calls: exact feature-only importer handoff."""
from importlib import import_module
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.kernel import Scope
from research.persistence.python_evaluation_packages import (
    PythonFeatureObjectPins, _check_numeric_development_feature, read_numeric_development_feature,
)


class FeatureReceiptTests(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.profile = SimpleNamespace(dataset_id=uuid4(), dataset_version_id=uuid4(),
                                       dataset_manifest_sha256="a" * 64)
        s, p = self.scope, self.profile
        self.data = {"bucket": "ar-sources", "version_id": "feature-1", "sha256": "b" * 64,
                     "size_bytes": 128, "schema_sha256": "c" * 64, "media_type": "text/csv",
                     "key": f"research-features/{s.workspace_id}/{s.project_id}/{p.dataset_id}/{p.dataset_version_id}/"
                            + "b" * 64}

    def test_read_exact_feature_and_leave_legacy_data_unclaimed(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(False,), (True,), (None,), (True,), (self.data,)]
        self.assertIsNone(read_numeric_development_feature(cursor, self.scope, self.profile))
        self.assertIsNone(read_numeric_development_feature(cursor, self.scope, self.profile))
        receipt = read_numeric_development_feature(cursor, self.scope, self.profile)
        self.assertEqual(receipt.model_dump(), self.data)
        self.assertEqual(cursor.execute.call_args.args[1], (
            self.scope.workspace_id, self.scope.project_id, self.profile.dataset_id,
            self.profile.dataset_version_id, self.profile.dataset_manifest_sha256))

    def test_reject_cross_project_key_and_substituted_schema_version_or_media(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(True,), (self.data | {"key": self.data["key"].replace(
            str(self.scope.project_id), str(uuid4()))},)]
        with self.assertRaisesRegex(PermissionError, "exact numeric dataset"):
            read_numeric_development_feature(cursor, self.scope, self.profile)
        feature = PythonFeatureObjectPins.model_validate({k: self.data[k] for k in PythonFeatureObjectPins.model_fields})
        request = SimpleNamespace(profile=self.profile, feature_object=feature)
        axis = SimpleNamespace(schema_sha256=self.data["schema_sha256"], media_type=self.data["media_type"])
        env = SimpleNamespace(datasets=[axis])
        cursor.fetchone.side_effect = [(True,), (self.data,)]
        _check_numeric_development_feature(cursor, self.scope, request, env)
        for change in ({"version_id": "different-1"}, {"schema_sha256": "d" * 64}, {"media_type": "application/json"}):
            cursor.fetchone.side_effect = [(True,), (self.data | change,)]
            with self.assertRaisesRegex(PermissionError, "imported feature receipt"):
                _check_numeric_development_feature(cursor, self.scope, request, env)

    def test_migration_is_write_once_and_separates_boolean_from_evaluator_receipt(self):
        migration = import_module("migrations.versions.0103_numeric_feature_receipts")
        self.assertEqual(migration.down_revision, "0102_numeric_dev_datasets")
        with patch.object(migration.op, "execute") as execute:
            migration.upgrade()
            sql = execute.call_args.args[0]
            migration.downgrade()
            self.assertIn("preserve registered numeric feature receipts", execute.call_args.args[0])
        self.assertIn("GRANT INSERT ON TABLE ar.numeric_development_features TO ar_benchmark_importer", sql)
        self.assertIn("v.frozen_at=transaction_timestamp()", sql)
        self.assertIn("numeric_development_features.object_version,'registered'", sql)
        self.assertIn("FORCE ROW LEVEL SECURITY", sql)
        self.assertIn("RETURNS boolean LANGUAGE sql SECURITY DEFINER", sql)
        self.assertIn("numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text) TO ar_evaluator", sql)
        self.assertIn("has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text) TO ar_control", sql)
        self.assertNotIn("vault.", sql)
        self.assertNotIn("GRANT UPDATE", sql)
        self.assertNotIn("GRANT DELETE", sql)
        self.assertNotIn("GRANT SELECT ON TABLE", sql)
