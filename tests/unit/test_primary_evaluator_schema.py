"""Startup never switches databases or pretends the evaluator resolver is installed."""
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from research.development import primary_profile as profile
from research.development.primary_profile import MIGRATION_FUNCTIONS, PREVIOUS_REVISION, REVISION, _verified_primary_revision


class PrimaryEvaluatorSchemaTests(unittest.TestCase):
    def test_base_and_complete_upgrade_are_the_only_accepted_proofs(self):
        flags_on = "|".join("t" for _ in MIGRATION_FUNCTIONS)
        prior_flags = flags_on.removesuffix("t") + "f"
        flags_off = "|".join("f" for _ in MIGRATION_FUNCTIONS)
        self.assertEqual(_verified_primary_revision(f"{PREVIOUS_REVISION}|t|6|{flags_off}|f|f|f|f|f|f"), PREVIOUS_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.PACKAGE_REVISION}|t|6|{prior_flags}|f|f|f|f|f|f"), profile.PACKAGE_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.NUMERIC_REVISION}|t|6|{prior_flags}|t|f|f|f|f|f"), profile.NUMERIC_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.FEATURE_REVISION}|t|6|{prior_flags}|t|t|f|f|f|f"), profile.FEATURE_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.LOCAL_RUNTIME_REVISION}|t|6|{prior_flags}|t|t|t|f|f|f"), profile.LOCAL_RUNTIME_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.BASELINE_REVISION}|t|6|{prior_flags}|t|t|t|t|f|f"), profile.BASELINE_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.ACTIVE_OWNER_REVISION}|t|6|{prior_flags}|t|t|t|t|t|f"), profile.ACTIVE_OWNER_REVISION)
        self.assertEqual(_verified_primary_revision(f"{profile.SCHEMA_USAGE_REVISION}|t|6|{flags_on}|t|t|t|t|t|f"), profile.SCHEMA_USAGE_REVISION)
        self.assertEqual(_verified_primary_revision(f"{REVISION}|t|6|{flags_on}|t|t|t|t|t|t"), REVISION)
        for proof in (
            f"{REVISION}|t|6|{prior_flags}|t|t|t|t|t|t",
            f"{REVISION}|t|6|{flags_on}|t|t|t|t|t|f",
            f"{profile.SCHEMA_USAGE_REVISION}|t|6|{flags_on}|t|t|t|t|t|t",
            f"{REVISION}|t|6|{flags_on}|t|t|t|t|f|t",
            f"{REVISION}|t|6|{flags_on}|t|f|t", f"{profile.PACKAGE_REVISION}|t|6|{flags_on}|t|f|f",
            f"{REVISION}|t|6|{flags_on}|t|t|f", f"{profile.FEATURE_REVISION}|t|6|{flags_on}|t|t|t",
            f"{profile.NUMERIC_REVISION}|t|6|{flags_on}|t|t|f",
            f"{PREVIOUS_REVISION}|t|6|t|t|t|t|t|t|t|t|t|t|t", f"{REVISION}|t|6|f|f|f|f|f|f|f|f|f|f|f",
            f"{REVISION}|t|5|t|t|t|t", f"{REVISION}|f|6|t|t|t|t", "unexpected|t|6|t|t|t|t|t|t|t|t|t|t|t",
        ):
            with self.subTest(proof=proof), self.assertRaises(RuntimeError):
                _verified_primary_revision(proof)

    @patch.object(profile, "selected", return_value=True)
    @patch.object(profile, "inspect_database")
    @patch.object(profile.socket, "socket")
    @patch.object(profile, "_docker")
    @patch.object(profile.subprocess, "run")
    def test_migrate_only_selected_primary_with_single_transaction(self, run, docker, socket, inspect, selected):
        root = Path(".")
        inspect.side_effect = [(61863, PREVIOUS_REVISION), (61863, REVISION)]
        socket.return_value.__enter__.return_value.connect_ex.return_value = 10061
        docker.return_value = "0"
        run.side_effect = [
            CompletedProcess([], 0, stdout="BEGIN; SELECT 1; COMMIT;"),
            CompletedProcess([], 0, stdout="BEGIN; SELECT 2; COMMIT;"),
            CompletedProcess([], 0, stdout="BEGIN; SELECT 3; COMMIT;"),
            CompletedProcess([], 0, stdout="BEGIN; SELECT 4; COMMIT;"),
            CompletedProcess([], 0),
        ]
        self.assertEqual(profile.migrate(root), REVISION)
        self.assertEqual(run.call_count, 5)
        generate, following, owner_policy, generated_references, apply = run.call_args_list
        self.assertIn(f"{PREVIOUS_REVISION}:{profile.EVALUATOR_REVISION}", generate.args[0])
        self.assertIn(f"{profile.EVALUATOR_REVISION}:{profile.BASELINE_REVISION}", following.args[0])
        self.assertIn(f"{profile.BASELINE_REVISION}:{profile.SCHEMA_USAGE_REVISION}", owner_policy.args[0])
        self.assertIn(f"{profile.SCHEMA_USAGE_REVISION}:{REVISION}", generated_references.args[0])
        self.assertIn("--sql", generate.args[0])
        self.assertIn(profile.CONTAINER, apply.args[0])
        self.assertIn(profile.DATABASE, apply.args[0])
        self.assertIn("recursion_admin", apply.args[0])
        sql = apply.kwargs["input"]
        self.assertEqual(sql.count("BEGIN READ WRITE;"), 1)
        self.assertEqual(sql.count("COMMIT;"), 1)
        self.assertIn("LOCK TABLE migration_meta.alembic_version", sql)
        self.assertIn("pending_python_evaluation_intents", sql)
        self.assertIn("dataset_input_kind_corpus", sql)
        self.assertIn("approve_local_python_runtime", sql)
        self.assertIn("local_runtime_review_approval_write", sql)
        self.assertNotIn("TO ar_runtime_approver", sql)
        self.assertIn("reserve_python_baseline", sql)
        self.assertIn("python_authorized_owner_active_lookup", sql)
        self.assertLess(sql.index("RESET ROLE;"), sql.index("SELECT 3;"))
        self.assertLess(sql.rindex("SET LOCAL ROLE recursion_migrator;"), sql.index("SELECT 4;"))
        self.assertLess(sql.index("SELECT 4;"), sql.rindex("RESET ROLE;"))
        self.assertIn("ar.python_generated_reference_pin", sql)
        self.assertIn("ar.plan_development_feature_receipt", sql)
        self.assertIn("SET LOCAL ROLE recursion_migrator;",sql)
        self.assertIn("status IN ('queued','running','reconciling')", docker.call_args.args[-1])

    @patch.object(profile, "selected", return_value=True)
    @patch.object(profile, "inspect_database", return_value=(61863, PREVIOUS_REVISION))
    @patch.object(profile.socket, "socket")
    @patch.object(profile.subprocess, "run")
    def test_migrate_refuses_if_application_is_online(self, run, socket, inspect, selected):
        socket.return_value.__enter__.return_value.connect_ex.return_value = 0
        with self.assertRaisesRegex(RuntimeError, "Stop the existing Recursion app"):
            profile.migrate(Path("."))
        run.assert_not_called()

    @patch.object(profile, "selected", return_value=True)
    @patch.object(profile, "inspect_database", return_value=(61863, profile.ACTIVE_OWNER_REVISION))
    @patch.object(profile.socket, "socket")
    @patch.object(profile, "_docker", return_value="0")
    @patch.object(profile.subprocess, "run")
    def test_discovery_rehearsal_preserves_paused_queued_jobs(self, run, docker, socket, inspect, selected):
        run.side_effect = [CompletedProcess([], 0, stdout="BEGIN; SELECT 1; COMMIT;"),
                           CompletedProcess([], 0, stdout="BEGIN; SELECT 2; COMMIT;"), CompletedProcess([], 0)]
        self.assertEqual(profile.migrate(Path("."), rehearse=True), profile.ACTIVE_OWNER_REVISION)
        socket.assert_not_called()
        self.assertIn("r.control_state='paused'", docker.call_args.args[-1])
        sql = run.call_args.kwargs["input"]
        self.assertIn("r.control_state='paused'", sql)
        self.assertIn("j.lease_owner IS NOT NULL OR j.lease_until IS NOT NULL", sql)
        self.assertIn("LOCK TABLE ar.research_runs, ar.jobs IN SHARE MODE", sql)
        self.assertIn("has_schema_privilege", sql)
        self.assertIn("historical_promotion_fence", sql)
        self.assertTrue(sql.rstrip().endswith("ROLLBACK;"))

    @patch.object(profile, "selected", return_value=True)
    @patch.object(profile, "inspect_database", return_value=(61863, profile.SCHEMA_USAGE_REVISION))
    @patch.object(profile.socket, "socket")
    @patch.object(profile, "_docker", return_value="0")
    @patch.object(profile.subprocess, "run")
    def test_existing_schema_usage_upgrade_renders_only_generated_references(self, run, docker, socket, inspect, selected):
        socket.return_value.__enter__.return_value.connect_ex.return_value = 10061
        run.side_effect = [CompletedProcess([], 0, stdout="BEGIN; SELECT 1; COMMIT;"), CompletedProcess([], 0)]
        self.assertEqual(profile.migrate(Path("."), rehearse=True), profile.SCHEMA_USAGE_REVISION)
        self.assertEqual(run.call_count, 2)
        generate, apply = run.call_args_list
        self.assertIn(f"{profile.SCHEMA_USAGE_REVISION}:{REVISION}", generate.args[0])
        sql = apply.kwargs["input"]
        self.assertIn("SET LOCAL ROLE recursion_migrator;", sql)
        self.assertNotIn("CREATE POLICY local_runtime_review_revision_read", sql)
        self.assertIn("ar.python_generated_reference_pin", sql)
        self.assertTrue(sql.rstrip().endswith("ROLLBACK;"))

    def test_malformed_offline_script_fails_before_any_write(self):
        with self.assertRaisesRegex(RuntimeError, "one Alembic transaction"):
            profile._migration_body("SELECT 1;")
