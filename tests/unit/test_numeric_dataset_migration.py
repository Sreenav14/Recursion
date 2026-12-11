"""Check exact 0101 function preconditions and reversible SQL changes."""
from importlib import import_module
from pathlib import Path
from unittest import TestCase
from uuid import UUID

from research.api.contracts import DatasetVersionView

migration = import_module("migrations.versions.0102_numeric_dev_datasets")


class NumericDatasetMigrationTests(TestCase):
    def test_legacy_functions_are_patchable_and_restorable(self):
        filenames = ("0101_python_evaluation_package.py", "0002_benchmark_inputs.py", "0080_execution_profiles.py")
        original = {}
        for signature, filename in zip((patch[0] for patch in migration._PATCHES[:3]), filenames):
            name = signature.split("(", 1)[0]
            source = Path("migrations/versions", filename).read_text(encoding="utf-8")
            original[signature] = source.split("CREATE FUNCTION " + name, 1)[1].split("$$;", 1)[0]
        actual = original.copy()
        for signature, before, after in migration._PATCHES:
            self.assertEqual(actual[signature].count(before), 1)
            actual[signature] = actual[signature].replace(before, after, 1)
        reuse, lifecycle, profile = actual.values()
        self.assertIn("target.plan->'development_dataset'", reuse)
        self.assertIn("old.draft->'profile'->>'dataset_manifest_sha256'", reuse)
        for clause in ("3 <> (", "corpus.status = 'frozen'", "split.split = 'development'",
                       "obj.sha256 = split.split_sha256", "research-development-cases/"):
            self.assertIn(clause, lifecycle)
        for clause in ("ar.sandbox_scope_active", "dataset.manifest_sha256",
                       "dataset.input_kind='retrieval' AND corpus.status='frozen'",
                       "dataset.input_kind='numeric_development' AND dataset.corpus_version_id IS NULL",
                       "split.id,split.split_sha256"):
            self.assertIn(clause, profile)
        for signature, before, after in reversed(migration._PATCHES):
            self.assertEqual(actual[signature].count(after), 1)
            actual[signature] = actual[signature].replace(after, before, 1)
        self.assertEqual(actual, original)

    def test_dataset_metadata_can_describe_numeric_data_without_a_corpus(self):
        row = DatasetVersionView(id=UUID(int=1), dataset_id=UUID(int=2),
                                 name="Forecast data", corpus_version_id=None,
                                 splits=[], verification_status="development_only")
        self.assertIsNone(row.model_dump(mode="json")["corpus_version_id"])
        self.assertEqual(row.verification_status, "development_only")


    def test_migration_preserves_predecessor_health_capabilities_in_both_directions(self):
        from unittest.mock import patch

        for direction in (migration.upgrade, migration.downgrade):
            with patch.object(migration.op, "execute") as execute:
                direction()
            clauses = [call.args[0] for call in execute.call_args_list
                       if "CHECK (capability IN" in call.args[0]]
            self.assertEqual(len(clauses), 1)
            for capability in ("ranking", "research", "knowledge", "evaluation", "import", "reports",
                               "objective_review", "objective_model"):
                self.assertIn("'" + capability + "'", clauses[0])
            self.assertIn("capability IN ('ranking'", clauses[0])


    def test_migration_rewrite_normalizes_multiline_windows_sql_markers(self):
        from unittest.mock import patch

        with patch.object(migration.op, "execute") as execute:
            migration._rewrite(*migration._PATCHES[1])
        sql = execute.call_args.args[0]
        self.assertIn("original text := replace($before$", sql)
        self.assertIn("replace(definition, original, replace($after$", sql)
        self.assertEqual(sql.count("chr(13)||chr(10), chr(10)"), 3)
