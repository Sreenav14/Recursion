"""The SQL discovery is scoped, bounded and kept separate from authorization."""
from importlib import import_module
from pathlib import Path
from unittest import TestCase
from unittest.mock import call, patch


migration = import_module("migrations.versions.0093_python_evaluation_intents")


class PendingPythonEvaluationMigrationTests(TestCase):
    def test_only_evaluator_can_discover(self):
        for sql in (migration._PENDING, migration._PROFILES):
            for boundary in ("SECURITY DEFINER SET search_path=pg_catalog,pg_temp",
                             "w=ar.workspace_context()", "ar.sandbox_scope_active(w,p)",
                             "pg_has_role(session_user,'ar_evaluator','MEMBER')"):
                self.assertIn(boundary, sql)
        with patch.object(migration.op, "execute") as execute:
            migration.upgrade()
            migration.downgrade()
        functions = ", ".join(migration._SIGNATURES)
        calls = execute.call_args_list
        start = calls.index(call(migration._PENDING))
        self.assertEqual(calls[start:start+4], [
            call(migration._PENDING), call(migration._PROFILES),
            call("REVOKE ALL ON FUNCTION " + functions + " FROM PUBLIC"),
            call("GRANT EXECUTE ON FUNCTION " + functions + " TO ar_evaluator"),
        ])
        self.assertIn(call("DROP FUNCTION " + functions), calls)
        self.assertIn("immutable_external_object_baseline", migration._BASELINE_TABLE)
        self.assertTrue(any("preserve bound external baseline" in step.args[0] for step in calls))
        self.assertNotIn("GRANT EXECUTE ON FUNCTION ar.external_object_baseline_manifest", migration._BASELINE_TABLE)
        self.assertIn("ar.object_profiles_live", migration._BASELINE_TABLE)

    def test_external_baseline_patch_matches_precise_predecessor_and_reverses(self):
        originals = {}
        for signature, filename in (
            (migration._BIND_SIGNATURE, "0082_object_result_handoff.py"),
            (migration._CLAIM_SIGNATURE, "0082_object_result_handoff.py"),
            (migration._REVISION_SIGNATURE, "0092_object_model_feedback.py"),
        ):
            raw = Path("migrations/versions", filename).read_text(encoding="utf-8")
            name = signature.split("(",1)[0].removesuffix("_original")
            originals[signature] = raw.split("CREATE FUNCTION " + name + "(",1)[1].split("$$;",1)[0]
        patched = originals.copy()
        for signature, before, after in migration._PATCHES:
            self.assertEqual(patched[signature].count(before), 1)
            patched[signature] = patched[signature].replace(before, after, 1)
        for signature, before, after in reversed(migration._PATCHES):
            self.assertEqual(patched[signature].count(after), 1)
            patched[signature] = patched[signature].replace(after, before, 1)
        self.assertEqual(patched, originals)


    def test_discovery_never_admits_or_returns_evidence_beyond_projection(self):
        sql = migration._PENDING
        for boundary in (
            "RETURNS TABLE (plan_id uuid, plan_sha256 text, proposal jsonb, manifests jsonb)",
            "SELECT r.plan_id, r.plan_sha256::text, draft.value, retained.manifests",
            "j.status='succeeded'", "j.lease_owner IS NULL", "automatic_restricted_execution",
            "(a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)",
            "a.deadline>clock_timestamp()+interval '10 seconds'", "i.plan_sha256=r.plan_sha256",
            "n.supersedes_plan_id", "NOT EXISTS (SELECT FROM ar.object_research_bindings",
            "NOT EXISTS (SELECT FROM ar.restricted_execution_phases", "ready_for_admission_review",
            "SELECT count(*)=1", "BETWEEN 2 AND 48000", "BETWEEN 2 AND 4096",
            "LIMIT CASE WHEN batch_size BETWEEN 1 AND 8 THEN batch_size ELSE 0 END",
        ):
            self.assertIn(boundary, sql)
        for forbidden in ("INSERT INTO", "UPDATE ar.", "DELETE FROM", "ar.enqueue_job",
                          "object_research_labels", "secret_key", "feature_object"):
            self.assertNotIn(forbidden, sql)

    def test_profile_lookup_reuses_current_approval_and_does_not_hide_ambiguity(self):
        sql = migration._PROFILES
        for boundary in ("ar.approved_execution_profile", "approved.metadata IS NOT NULL",
                         "registered.workspace_manifest_sha256=manifest_sha", "research-python-v2",
                         "numeric-metrics", "LIMIT 2", "jsonb_object_agg(field.key,field.value)"):
            self.assertIn(boundary, sql)
        for forbidden in ("approved_by", "registered_by", "feature_object", "'secret'"):
            self.assertNotIn(forbidden, sql)
