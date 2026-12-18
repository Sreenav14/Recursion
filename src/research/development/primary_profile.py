"""Select the single promoted database for this local Recursion checkout."""

from importlib.util import find_spec
import json
from os import pathsep
from pathlib import Path
import re
import socket
import subprocess
import sys
from uuid import UUID

from .pilot_replay_store import OwnerPilotReplayStore

CONTAINER = "recursion-db-rehearsal-071-087"
DATABASE = "recursion_rehearsal_071_087"
PREVIOUS_REVISION = "0092_object_model_feedback"
EVALUATOR_REVISION = "0093_python_evaluation_intents"
RUNTIME_REVISION = "0094_python_runtime_claims"
DIAGNOSTIC_REVISION = "0095_workspace_guest_checks"
PUBLICATION_REVISION = "0096_exec_manifest_publish"
REVIEW_STATUS_REVISION = "0097_python_review_status"
SUCCESSOR_REVISION = "0098_object_successor_manifest"
PLAN_REVIEW_REVISION = "0099_python_plan_review"
PLAN_AUTHORIZATION_REVISION = "0100_python_plan_authorization"
PACKAGE_REVISION = "0101_python_evaluation_package"
NUMERIC_REVISION = "0102_numeric_dev_datasets"
FEATURE_REVISION = "0103_numeric_feature_receipts"
LOCAL_RUNTIME_REVISION = "0104_local_runtime_review"
BASELINE_REVISION = "0105_python_baseline_handoff"
ACTIVE_OWNER_REVISION = "0106_python_active_owner"
DISCOVERY_REVISION = "0107_shared_research_scopes"
SCHEMA_USAGE_REVISION = "0108_research_schema_usage"
GENERATED_REFERENCE_REVISION = "0109_generated_references"
PUBLIC_CONSENT_REVISION = "0110_python_public_consent"
EXACT_RUNTIME_REVISION = "0111_exact_runtime_project"
EXACT_RUNTIME_RLS_REVISION = "0112_exact_runtime_rls"
REVISION = "0113_registered_cancel"
_EXACT_RUNTIME_RLS_SCHEMA = """(SELECT count(*) FROM pg_policies
    WHERE schemaname='ar' AND roles=ARRAY['recursion_migrator']::name[]
    AND (tablename,policyname,cmd) IN (
        ('runtime_revisions','local_runtime_review_revision_read','SELECT'),
        ('runtime_revisions','local_runtime_review_revision_lock','UPDATE'),
        ('runtime_approvals','local_runtime_review_approval_read','SELECT'),
        ('runtime_approvals','local_runtime_review_approval_write','INSERT'),
        ('runtime_revocations','local_runtime_review_revocation_read','SELECT'))
    AND concat(qual, with_check) LIKE '%additional_workspace_id%'
    AND concat(qual, with_check) LIKE '%additional_project_id%'
    AND (cmd <> 'UPDATE' OR with_check='false'))=5"""
_EXACT_RUNTIME_SCHEMA = """EXISTS (SELECT FROM pg_constraint
    WHERE conrelid=to_regclass('ar.local_runtime_review_policy')
    AND confrelid=to_regclass('ar.projects') AND contype='f' AND confmatchtype='f'
    AND conname='local_runtime_review_exact_scope' AND convalidated)"""
_PUBLIC_CONSENT_SCHEMA = """EXISTS (SELECT FROM pg_attribute
    WHERE attrelid=to_regclass('ar.python_plan_authorizations')
    AND attname='public_hosts_sha256' AND NOT attisdropped AND NOT attnotnull
    AND atttypid='ar.sha256'::regtype)"""
_NUMERIC_SCHEMA = """EXISTS (
    SELECT FROM pg_constraint
    WHERE conrelid='ar.dataset_versions'::regclass AND conname='dataset_input_kind_corpus' AND convalidated
) AND EXISTS (
    SELECT FROM pg_attribute WHERE attrelid='ar.dataset_versions'::regclass
    AND attname='input_kind' AND attnotnull AND NOT attisdropped
) AND EXISTS (
    SELECT FROM pg_attribute WHERE attrelid='ar.dataset_versions'::regclass
    AND attname='corpus_version_id' AND NOT attnotnull AND NOT attisdropped
) AND EXISTS (
    SELECT FROM pg_constraint WHERE conrelid='ar.benchmark_imports'::regclass
    AND conname='benchmark_import_input_kind' AND convalidated
)"""
_FEATURE_SCHEMA = """EXISTS (
    SELECT FROM pg_class c WHERE c.oid=to_regclass('ar.numeric_development_features')
      AND c.relrowsecurity AND c.relforcerowsecurity
) AND to_regprocedure('ar.numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text)') IS NOT NULL
  AND to_regprocedure('ar.has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text)') IS NOT NULL"""
_LOCAL_RUNTIME_SCHEMA = """EXISTS (
    SELECT FROM pg_class c WHERE c.oid=to_regclass('ar.local_runtime_review_policy')
      AND c.relowner='recursion_migrator'::regrole
) AND EXISTS (
    SELECT FROM pg_proc p
    WHERE p.oid=to_regprocedure('ar.approve_local_python_runtime(uuid,uuid,uuid,text,text)')
      AND p.prosecdef AND p.proowner='recursion_migrator'::regrole
      AND NOT EXISTS (
          SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) acl
          WHERE acl.grantee=0 AND acl.privilege_type='EXECUTE'
      )
)"""
_LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS = """
-- Legacy 0090 ran as the selected database owner, not the limited migrator.
-- Authorize this deployment's definer only. No worker or approver login gets table rights.
GRANT SELECT ON ar.runtime_revisions, ar.runtime_approvals, ar.runtime_revocations TO recursion_migrator;
GRANT INSERT ON ar.runtime_approvals TO recursion_migrator;
GRANT UPDATE (registered_at) ON ar.runtime_revisions TO recursion_migrator;
CREATE POLICY local_runtime_review_revision_read ON ar.runtime_revisions FOR SELECT TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revisions.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id)
           OR k.target_workspace_id=runtime_revisions.workspace_id)
));
CREATE POLICY local_runtime_review_revision_lock ON ar.runtime_revisions FOR UPDATE TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revisions.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id)
           OR k.target_workspace_id=runtime_revisions.workspace_id)
)) WITH CHECK (false);
CREATE POLICY local_runtime_review_approval_read ON ar.runtime_approvals FOR SELECT TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_approvals.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_approvals.workspace_id,runtime_approvals.project_id)
           OR k.target_workspace_id=runtime_approvals.workspace_id)
));
CREATE POLICY local_runtime_review_revocation_read ON ar.runtime_revocations FOR SELECT TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revocations.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revocations.workspace_id,runtime_revocations.project_id)
           OR k.target_workspace_id=runtime_revocations.workspace_id)
));
CREATE POLICY local_runtime_review_approval_write ON ar.runtime_approvals FOR INSERT TO recursion_migrator
WITH CHECK (workspace_id=ar.workspace_context() AND approved_by=session_user AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_approvals.runtime_sha256
      AND k.target_workspace_id=runtime_approvals.workspace_id AND k.approver=session_user
));
"""
_BASELINE_FUNCTIONS = (
    "ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text)",
    "ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea)",
    "ar.record_python_baseline_version(uuid,uuid,uuid,text,text,text,text,text)",
    "ar.finish_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea)",
)
_BASELINE_SCHEMA = " AND ".join(
    f"""EXISTS (
        SELECT FROM pg_proc p WHERE p.oid=to_regprocedure('{signature}')
          AND p.prosecdef AND p.proowner='recursion_migrator'::regrole
          AND NOT EXISTS (
              SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) acl
              WHERE acl.grantee=0 AND acl.privilege_type='EXECUTE'
          )
    )"""
    for signature in _BASELINE_FUNCTIONS
)
_ACTIVE_OWNER_SCHEMA = """EXISTS (
    SELECT FROM pg_policy p WHERE p.polrelid=to_regclass('ar.users')
      AND p.polname='python_authorized_owner_active_lookup' AND p.polcmd='r'
      AND p.polroles=ARRAY['recursion_migrator'::regrole::oid]
)"""
_SHARED_RESEARCH_SCHEMA = """EXISTS (
    SELECT FROM pg_proc p WHERE p.oid=to_regprocedure('ar.shared_research_scopes(uuid,uuid)')
      AND p.prosecdef AND p.proowner='recursion_migrator'::regrole
      AND has_function_privilege(to_regrole('recursion_lab_91cce7eb_research'),p.oid,'EXECUTE')
      AND NOT EXISTS (
          SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) acl
          WHERE acl.grantee=0 AND acl.privilege_type='EXECUTE'
      )
)"""
_DISCOVERY_USAGE = "has_schema_privilege(to_regrole('recursion_lab_91cce7eb_research'),'ar','USAGE')"
_GENERATED_REFERENCE_FUNCTIONS = (
    ("ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text)", ("ar_control",)),
    ("ar.python_generated_reference_pin(uuid,uuid,uuid,text)", ("ar_control", "ar_evaluator")),
)
_GENERATED_REFERENCE_SCHEMA = " AND ".join(
    f"""EXISTS (
        SELECT FROM pg_proc p WHERE p.oid=to_regprocedure('{signature}')
          AND p.prosecdef AND p.proowner='recursion_migrator'::regrole
          AND NOT EXISTS (
              SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) acl
              WHERE acl.grantee=0 AND acl.privilege_type='EXECUTE'
          )
          AND {" AND ".join(f"has_function_privilege('{role}',p.oid,'EXECUTE')" for role in roles)}
    )"""
    for signature, roles in _GENERATED_REFERENCE_FUNCTIONS
)
COMPATIBLE_REVISIONS = (PREVIOUS_REVISION, EVALUATOR_REVISION, RUNTIME_REVISION, DIAGNOSTIC_REVISION,
                        PUBLICATION_REVISION, REVIEW_STATUS_REVISION, SUCCESSOR_REVISION, PLAN_REVIEW_REVISION,
                        PLAN_AUTHORIZATION_REVISION, PACKAGE_REVISION, NUMERIC_REVISION, FEATURE_REVISION,
                        LOCAL_RUNTIME_REVISION, BASELINE_REVISION, ACTIVE_OWNER_REVISION, DISCOVERY_REVISION,
                        SCHEMA_USAGE_REVISION, GENERATED_REFERENCE_REVISION, PUBLIC_CONSENT_REVISION, EXACT_RUNTIME_REVISION, EXACT_RUNTIME_RLS_REVISION, REVISION)
MIGRATION_FUNCTIONS = (
    "ar.pending_python_evaluation_intents(uuid,uuid,integer)",
    "ar.python_approved_profiles_for_manifest(uuid,uuid,text)",
    "ar.claim_object_research_for_image(uuid,uuid,text,integer,boolean,text)",
    "ar.read_workspace_guest_checks(uuid,uuid,uuid)",
    "ar.reserve_execution_manifest_publication(uuid,uuid,uuid,text,text,bytea)",
    "ar.next_execution_manifest_registration(uuid,uuid)",
    "ar.read_python_review_status(uuid,uuid,uuid,text)",
    "ar.control_retained_successor_manifest(uuid,uuid,uuid,text,text,uuid,text,integer,text)",
    "ar.python_plan_review_view(uuid,uuid,uuid,text)",
    "ar.python_plan_review_allows_baseline(uuid,uuid,uuid,text,text,integer,text)",
    "ar.next_authorized_python_plan(uuid,uuid,text)",
    "ar.pending_python_evaluation_packages(uuid,uuid,integer)",
    "ar.finish_python_evaluation_package(uuid,uuid,uuid,text,text,text)",
    "ar.approved_python_evaluation_package(uuid,uuid,uuid,text)",
    "ar.approved_python_package_selector(uuid,uuid,uuid)",
    "ar.shared_research_scopes(uuid,uuid)",
)
_SCHEMA_PROOFS = tuple("|".join("t" if i < installed else "f" for i in range(len(MIGRATION_FUNCTIONS)))
                       for installed in (0, 2, 3, 4, 6, 7, 8, 10, 11, 15, 15, 15, 15, 15, 15, 16, 16, 16, 16, 16, 16, 16))
_REGISTERED_CANCEL_FUNCTIONS = {
    "ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid)": "ar_control",
    "ar.can_cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid)": "ar_control",
    "ar.registered_python_cancel_cleanup_pending(uuid,uuid,uuid,text)": "ar_control",
    "ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean)": "ar_execution",
}
_REGISTERED_CANCEL_SCHEMA = " AND ".join(
    f"""coalesce((SELECT p.prosecdef AND p.proowner='recursion_migrator'::regrole
        AND has_function_privilege('{role}',p.oid,'EXECUTE')
        AND NOT EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                        WHERE a.grantee NOT IN (p.proowner,'{role}'::regrole) AND a.privilege_type='EXECUTE')
        FROM pg_proc p WHERE p.oid=to_regprocedure('{signature}')),false)"""
    for signature, role in _REGISTERED_CANCEL_FUNCTIONS.items()
) + """
    AND EXISTS (SELECT FROM pg_attribute WHERE attrelid='ar.research_runs'::regclass
        AND attname='registered_cancel_comparison_id' AND atttypid='uuid'::regtype AND NOT attisdropped)
    AND coalesce((SELECT p.proowner='recursion_migrator'::regrole
        AND NOT EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                        WHERE a.grantee<>p.proowner AND a.privilege_type='EXECUTE')
        FROM pg_proc p WHERE p.oid=to_regprocedure(
            'ar.finish_restricted_cleanup_original(uuid,uuid,uuid,text,bigint,boolean)')),false)
"""
MARKER = ".local/recursion-primary.json"
PRIVATE_DIRECTORY = ".local/dev-rehearsal-071-087"
SELECTION = {"container": CONTAINER, "database": DATABASE}
REGULAR_WORKSPACE = "3908aa48-e7f0-5693-99fe-49fc8f9ebcd5"
SJ_KNOWLEDGE_WORKSPACE = "d85d5a5d-b59c-56aa-8a4d-a3b9f4ba71ee"
REGULAR_NEW_PROJECTS_SINCE = "2026-12-06T19:33:00Z"
REGULAR_KNOWLEDGE_ROUTES = {
    ("POST", "/sources"),
    ("POST", "/corpora"),
}


def regular_knowledge_workspace(env):
    """Stay disabled unless the promoted local deployment explicitly commissions storage and search."""
    if env.get("RECURSION_ENABLE_SJ_KNOWLEDGE") == "1":
        return UUID(SJ_KNOWLEDGE_WORKSPACE)
    if env.get("RECURSION_ENABLE_PROMOTED_REGULAR_KNOWLEDGE") != "1":
        return None
    return UUID(REGULAR_WORKSPACE)


def regular_knowledge_workspaces(env):
    """Additional exact scopes are supplied only by the owner startup process."""
    raw = env.get("RECURSION_COMMISSIONED_KNOWLEDGE_WORKSPACES", "[]")
    values = json.loads(raw)
    if type(values) is not list or len(values) > 32 or any(type(value) is not str for value in values):
        raise ValueError("Invalid commissioned knowledge workspace list")
    scopes = frozenset(UUID(value) for value in values)
    if len(scopes) != len(values) or any(str(UUID(value)) != value or not UUID(value).int for value in values):
        raise ValueError("Invalid commissioned knowledge workspace identity")
    legacy = regular_knowledge_workspace(env)
    return scopes | ({legacy} if legacy is not None else set())


def valid_local_offline_investigation(body, plan):
    """Admit no-model approval of a saved investigation-only plan."""
    if (not isinstance(body, dict) or body.get("model_execution", "offline") != "offline"
            or body.get("model_budget") is not None
            or body.get("fetch_public_references", False) is not False
            or body.get("automatic_restricted_execution", False) is not False
            or not isinstance(plan, dict)):
        return False
    scope = plan.get("experimental_execution_scope")
    return (isinstance(scope, dict) and scope.get("mode") == "investigation_only"
            and all(plan.get(flag, False) is False for flag in
                    ("experiment_required", "generate_workspace", "python_evaluation_draft"))
            and all(plan.get(field) is None for field in
                    ("fixture", "fixture_sha256", "snapshot_id", "restricted_contract")))


def valid_local_fixture_approval(body, plan):
    """Only a saved, version-pinned built-in experiment may use this offline path."""
    from ..evaluation.repository_fixtures import FIXTURES

    if not isinstance(body, dict) or not isinstance(plan, dict):
        return False
    if (body.get("model_execution", "offline") != "offline" or body.get("model_budget") is not None
            or any(body.get(key, False) is not False for key in (
                "fetch_public_references", "save_public_references", "automatic_restricted_execution"))):
        return False
    scope = plan.get("experimental_execution_scope")
    name = plan.get("fixture")
    fixture = FIXTURES.get(name) if isinstance(name, str) else None
    return bool(fixture and isinstance(scope, dict) and scope.get("mode") == "bundled_fixture"
                and not scope.get("blockers") and plan.get("fixture_sha256") == fixture.fingerprint()
                and plan.get("snapshot_id") is None and plan.get("restricted_contract") is None
                and not plan.get("generate_workspace") and not plan.get("python_evaluation_draft"))


def valid_local_experiment_approval(body):
    """Enforce the promoted profile's limits for automatic restricted execution."""
    if body.get("model_execution") != "local_development":
        return False
    budget = body.get("model_budget")
    if not isinstance(budget, dict) or body.get("fetch_public_references", False) is not False:
        return False
    calls, tokens, iterations = (budget.get(k) for k in ("max_calls", "max_tokens", "max_iterations"))
    return (type(calls) is int and 2 <= calls <= 6 and type(tokens) is int and 512 <= tokens <= 24_000
            and type(iterations) is int and 0 <= iterations <= 1)


def regular_feature_for_write(method, path):
    """Identify established routes; never infer admission from a path prefix."""
    if (method, path) in REGULAR_KNOWLEDGE_ROUTES or (
        method == "POST" and re.fullmatch(r"/sources/[0-9a-f-]{36}/versions|/research/intakes/[0-9a-f-]{36}/run/references", path)
    ) or (method == "PUT" and re.fullmatch(r"/knowledge/index/[0-9a-f-]{36}", path)):
        return "knowledge"
    if (method, path) == ("POST", "/datasets/development-inputs"):
        return "numeric_import"
    if method == "POST" and re.fullmatch(r"/research/intakes/[0-9a-f-]{36}/run/execution", path):
        return "sandbox"
    return None


DOCKER = ("docker", "--context", "desktop-linux")


def selected(root):
    path = root / MARKER
    if not path.exists():
        return False
    OwnerPilotReplayStore._safe_directory(path.parent)
    if OwnerPilotReplayStore._file(path).st_size > 1024 or json.loads(path.read_text(encoding="utf-8")) != SELECTION:
        raise RuntimeError("Invalid Recursion primary database selection; no fallback to the old database.")
    return True


def private_directory(root):
    directory = root / PRIVATE_DIRECTORY
    OwnerPilotReplayStore._safe_directory(directory.parent)
    OwnerPilotReplayStore._safe_directory(directory)
    return directory


def _docker(root, *args):
    result = subprocess.run([*DOCKER, *args], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30)
    if result.returncode:
        raise RuntimeError(f"Could not {args[0]} configured Recursion infrastructure.")
    return result.stdout.strip()


def inspect_database(root):
    if _docker(root, "inspect", "--format", '{{index .Config.Labels "recursion.disposable.rehearsal"}}', CONTAINER) != "071-087":
        raise RuntimeError("The selected database container identity does not match.")
    m = re.fullmatch(r"127\.0\.0\.1:(\d+)", _docker(root, "port", CONTAINER, "5432/tcp"))
    if not m or int(m[1]) in (15432, 25432):
        raise RuntimeError("The selected database must use its existing private loopback mapping.")
    query = ("SELECT version_num, to_regclass('archived_original_checkpoints.checkpoints') IS NOT NULL, "
             "(SELECT count(*) FROM ar.jobs WHERE last_error_code='historical_promotion_fence' "
             "AND status='cancelled' AND lease_owner IS NULL), "
             + ", ".join(f"to_regprocedure('{function}') IS NOT NULL" for function in MIGRATION_FUNCTIONS[:-1])
             + f", ({_SHARED_RESEARCH_SCHEMA} AND (version_num NOT IN ('{SCHEMA_USAGE_REVISION}', '{GENERATED_REFERENCE_REVISION}', '{PUBLIC_CONSENT_REVISION}', '{EXACT_RUNTIME_REVISION}', '{EXACT_RUNTIME_RLS_REVISION}', '{REVISION}') OR {_DISCOVERY_USAGE}))"
             + f", ({_NUMERIC_SCHEMA}), ({_FEATURE_SCHEMA}), ({_LOCAL_RUNTIME_SCHEMA}), ({_BASELINE_SCHEMA}), ({_ACTIVE_OWNER_SCHEMA}) "
             + f", ({_GENERATED_REFERENCE_SCHEMA}), ({_PUBLIC_CONSENT_SCHEMA}), ({_EXACT_RUNTIME_SCHEMA}), ({_EXACT_RUNTIME_RLS_SCHEMA}), ({_REGISTERED_CANCEL_SCHEMA}) FROM migration_meta.alembic_version")
    proof = _docker(root, "exec", "--user", "postgres", "-e",
                    "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=4000", CONTAINER,
                    "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "recursion_admin", "-d", DATABASE, "-c", query)
    version = _verified_primary_revision(proof)
    return int(m[1]), version


def _verified_primary_revision(proof):
    for version, expected in zip(COMPATIBLE_REVISIONS, _SCHEMA_PROOFS, strict=True):
        index = COMPATIBLE_REVISIONS.index(version)
        numeric, features, runtime, baseline, active_owner = (
            "t" if index >= COMPATIBLE_REVISIONS.index(introduced) else "f"
            for introduced in (NUMERIC_REVISION, FEATURE_REVISION, LOCAL_RUNTIME_REVISION,
                               BASELINE_REVISION, ACTIVE_OWNER_REVISION)
        )
        generated = "t" if index >= COMPATIBLE_REVISIONS.index(GENERATED_REFERENCE_REVISION) else "f"
        public_consent = "t" if index >= COMPATIBLE_REVISIONS.index(PUBLIC_CONSENT_REVISION) else "f"
        exact_runtime = "t" if index >= COMPATIBLE_REVISIONS.index(EXACT_RUNTIME_REVISION) else "f"
        exact_rls = "t" if index >= COMPATIBLE_REVISIONS.index(EXACT_RUNTIME_RLS_REVISION) else "f"
        registered_cancel = "t" if version == REVISION else "f"
        if proof == f"{version}|t|6|{expected}|{numeric}|{features}|{runtime}|{baseline}|{active_owner}|{generated}|{public_consent}|{exact_runtime}|{exact_rls}|{registered_cancel}":
            return version
    raise RuntimeError("Primary database migration, checkpoint archive, or historical job fence is missing.")


def _migration_body(offline_sql):
    sql = offline_sql.strip()
    if not (sql.startswith("BEGIN;") and sql.endswith("COMMIT;")):
        raise RuntimeError("Selected migration did not produce one Alembic transaction.")
    return sql.removeprefix("BEGIN;").removesuffix("COMMIT;")


def migrate(root, *, rehearse=False):
    """Validate or apply the same allowlisted transaction on the selected primary."""
    if type(rehearse) is not bool:
        raise ValueError("Choose whether this transaction should roll back.")
    if not selected(root):
        raise RuntimeError("The promoted Recursion database is not selected.")
    _, current = inspect_database(root)
    if current == REVISION:
        if rehearse:
            raise RuntimeError("The selected primary is already at head; no pending upgrade was rehearsed.")
        return current
    # Scope discovery is additive and does not update jobs or take over leases.
    # Keep the stronger offline checks for deployments with other migrations pending.
    unsafe_jobs = "status IN ('queued','running','reconciling')"
    if current in (ACTIVE_OWNER_REVISION, DISCOVERY_REVISION):
        unsafe_jobs = """(j.status IN ('running','reconciling') OR j.status='queued' AND (
            j.lease_owner IS NOT NULL OR j.lease_until IS NOT NULL OR NOT EXISTS (
            SELECT FROM ar.research_runs r WHERE (r.workspace_id,r.project_id)=(j.workspace_id,j.project_id)
              AND r.control_state='paused' AND j.id IN (r.investigation_job_id,r.experiment_job_id,
                   r.specialist_job_id,r.adaptive_job_id,r.confirmation_job_id)
        )))"""
    else:
        for port in (18000, 5175):
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    raise RuntimeError("Stop the existing Recursion app with research dev down before migrating.")
    active = _docker(root, "exec", "--user", "postgres", "-e",
                     "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000", CONTAINER,
                     "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "recursion_admin", "-d", DATABASE,
                     "-c", f"SELECT count(*) FROM ar.jobs j WHERE {unsafe_jobs}")
    if active != "0":
        raise RuntimeError("Active jobs prevent an additive Recursion upgrade.")
    def render(before, after):
        offline = subprocess.run(
            [sys.executable, "-B", "-m", "alembic", "upgrade", f"{before}:{after}", "--sql"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        if offline.returncode:
            raise RuntimeError("Could not generate the selected Alembic migration.")
        return _migration_body(offline.stdout)

    # The 0093 migration replaces an existing admin-owned function without
    # changing its owner. Every newly created definer must retain the limited
    # migration owner, including later steps in the same transaction.
    parts = []
    if current == PREVIOUS_REVISION:
        parts.append(render(current, EVALUATOR_REVISION))
    if current not in (BASELINE_REVISION, ACTIVE_OWNER_REVISION, DISCOVERY_REVISION, SCHEMA_USAGE_REVISION, GENERATED_REFERENCE_REVISION, PUBLIC_CONSENT_REVISION, EXACT_RUNTIME_REVISION, EXACT_RUNTIME_RLS_REVISION):
        parts.append("GRANT EXECUTE ON FUNCTION ar.resolve_runtime_catalog(uuid,uuid,text) TO recursion_migrator;")
        parts.append("SET LOCAL ROLE recursion_migrator;")
        parts.append(render(EVALUATOR_REVISION if current == PREVIOUS_REVISION else current, BASELINE_REVISION))
        parts.append("RESET ROLE;")
        if current != LOCAL_RUNTIME_REVISION:
            parts.append(_LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS)
    # Only the existing table owner can add the definers' narrow SELECT policies.
    if current not in (SCHEMA_USAGE_REVISION, GENERATED_REFERENCE_REVISION, PUBLIC_CONSENT_REVISION, EXACT_RUNTIME_REVISION, EXACT_RUNTIME_RLS_REVISION):
        parts.append(render(current if current in (ACTIVE_OWNER_REVISION, DISCOVERY_REVISION) else BASELINE_REVISION,
                            SCHEMA_USAGE_REVISION))
    # Existing baseline and package functions belong to the migration owner.
    # Run the new definitions under that same restricted role.
    if current not in (EXACT_RUNTIME_REVISION, EXACT_RUNTIME_RLS_REVISION):
        parts.append("SET LOCAL ROLE recursion_migrator;")
        parts.append(render(current if current in (GENERATED_REFERENCE_REVISION, PUBLIC_CONSENT_REVISION)
                            else SCHEMA_USAGE_REVISION, EXACT_RUNTIME_REVISION))
        parts.append("RESET ROLE;")
    # Only the existing runtime table owner can update its RLS policies.
    if current != EXACT_RUNTIME_RLS_REVISION:
        parts.append(render(EXACT_RUNTIME_REVISION, EXACT_RUNTIME_RLS_REVISION))
    parts.extend(("SET LOCAL ROLE recursion_migrator;",
                  render(EXACT_RUNTIME_RLS_REVISION, REVISION), "RESET ROLE;"))
    ddl = "\n".join(parts)
    checks = " OR ".join(
        f"coalesce((SELECT p.proowner = 'recursion_migrator'::regrole FROM pg_proc p "
        f"WHERE p.oid = to_regprocedure('{signature}')), false) IS NOT TRUE"
        for signature in MIGRATION_FUNCTIONS
    )
    finish = "ROLLBACK" if rehearse else "COMMIT"
    grant_lock = ""
    grant_check = ""
    if current == EXACT_RUNTIME_RLS_REVISION:
        grant_lock = "LOCK TABLE ar.python_plan_authorizations, ar.python_plan_authorization_revocations IN SHARE MODE;"
        grant_check = """
    IF EXISTS (
        SELECT FROM ar.python_plan_authorizations a WHERE a.expires_at>clock_timestamp()
        AND NOT EXISTS (SELECT FROM ar.python_plan_authorization_revocations v
            WHERE (v.workspace_id,v.project_id,v.plan_id)=(a.workspace_id,a.project_id,a.plan_id))
        AND NOT EXISTS (SELECT FROM ar.research_runs r
            WHERE (r.workspace_id,r.project_id,r.plan_id)=(a.workspace_id,a.project_id,a.plan_id))
    ) THEN RAISE EXCEPTION 'Pending automatic authorization prevents a selected primary upgrade'; END IF;
"""
    sql = f"""
BEGIN READ WRITE;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='20s';
LOCK TABLE migration_meta.alembic_version IN ACCESS EXCLUSIVE MODE;
LOCK TABLE ar.research_runs, ar.jobs IN SHARE MODE;
{grant_lock}
DO $check$ BEGIN
    IF current_database() <> '{DATABASE}' OR
       (SELECT array_agg(version_num) FROM migration_meta.alembic_version)
         IS DISTINCT FROM ARRAY['{current}']::varchar[] THEN
        RAISE EXCEPTION 'Selected database identity or starting revision changed';
    END IF;
    IF EXISTS(SELECT FROM ar.jobs j WHERE {unsafe_jobs}) THEN
        RAISE EXCEPTION 'Active jobs prevent a selected primary upgrade';
    END IF;
{grant_check}
END $check$;
{ddl}
DO $check$ BEGIN
    IF (SELECT array_agg(version_num) FROM migration_meta.alembic_version)
         IS DISTINCT FROM ARRAY['{REVISION}']::varchar[] OR ({checks}) OR NOT ({_NUMERIC_SCHEMA})
         OR NOT ({_FEATURE_SCHEMA}) OR NOT ({_LOCAL_RUNTIME_SCHEMA}) OR NOT ({_BASELINE_SCHEMA}) OR NOT ({_ACTIVE_OWNER_SCHEMA})
         OR NOT ({_SHARED_RESEARCH_SCHEMA}) OR ({_DISCOVERY_USAGE}) IS NOT TRUE
         OR NOT ({_GENERATED_REFERENCE_SCHEMA}) OR NOT ({_PUBLIC_CONSENT_SCHEMA})
         OR NOT ({_EXACT_RUNTIME_SCHEMA}) OR NOT ({_EXACT_RUNTIME_RLS_SCHEMA})
         OR NOT ({_REGISTERED_CANCEL_SCHEMA})
         OR (SELECT count(*) FROM ar.jobs WHERE last_error_code='historical_promotion_fence'
                 AND status='cancelled' AND lease_owner IS NULL) <> 6 THEN
        RAISE EXCEPTION 'Python evaluator resolver migration did not verify';
    END IF;
END $check$;
{finish};
"""
    result = subprocess.run(
        [*DOCKER, "exec", "-i", "--user", "postgres", CONTAINER, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
         "-v", "VERBOSITY=verbose", "-U", "recursion_admin", "-d", DATABASE],
        cwd=root, input=sql, capture_output=True, text=True, encoding="utf-8", timeout=90,
    )
    if result.returncode:
        match = re.search(r"^ERROR:\s+([A-Z0-9]{5}):", result.stderr, re.MULTILINE)
        diagnosis = " SQLSTATE " + match.group(1) + "." if match else ""
        raise RuntimeError("The selected primary migration failed; uncommitted schema changes were rolled back."
                           + diagnosis)
    observed = inspect_database(root)[1]
    if observed != (current if rehearse else REVISION):
        raise RuntimeError("Selected primary revision did not match the verified transaction outcome.")
    return observed


def prepare(root, *, start_infra):
    from ..api.settings import merge_environment
    from .primary_runtime import build_primary_runtime

    if start_infra:
        # Never run Compose here: it would start the original database.
        for name, label in (
            (CONTAINER, '{{index .Config.Labels "recursion.disposable.rehearsal"}}|071-087'),
            ("recursion-dev-object-store-1", '{{index .Config.Labels "com.docker.compose.service"}}|object-store'),
            ("recursion-dev-opensearch-1", '{{index .Config.Labels "com.docker.compose.service"}}|opensearch'),
        ):
            fmt, expected = label.split("|")
            if _docker(root, "inspect", "--format", fmt, name) != expected:
                raise RuntimeError(f"Existing {name} service identity did not match; no substitute was created.")
            if _docker(root, "inspect", "--format", "{{.State.Running}}", name) != "true":
                _docker(root, "start", name)
    port, revision = inspect_database(root)
    env = merge_environment(env_file=root / ".env")
    primary = build_primary_runtime(root, port=port, revision=revision, old=env)
    primary = configure_kafka(root, primary, env)
    if any(name == "evaluation" and worker_env.get("RECURSION_ENABLE_NUMERIC_IMPORT") == "1"
           for name, _, worker_env in primary["PRIMARY_WORKERS"]):
        # Only expose the route when the existing evaluator was configured to import.
        # Queueing still needs a current heartbeat for the individual project.
        primary["PRIMARY_API_ENV"] = primary["PRIMARY_API_ENV"] | {"RECURSION_ENABLE_NUMERIC_IMPORT": "1"}
    return primary


def configure_kafka(root, primary, env):
    """Connect the approved Kafka route to the existing primary research worker."""
    from ..persistence.research_kafka import KAFKA_ENV_KEYS, KafkaSettings

    if KafkaSettings.from_environment(env, root=root) is None:
        return primary
    workers = primary["PRIMARY_WORKERS"]
    if sum(name == "research" for name, _, _ in workers) != 1:
        raise RuntimeError("Kafka requires exactly one configured shared research worker.")
    cfg = {name: env[name] for name in KAFKA_ENV_KEYS if name in env}
    # The API only records the outbox event. It never needs broker credentials.
    api = primary["PRIMARY_API_ENV"] | {"RECURSION_RESEARCH_INITIATION_OUTBOX": "1"}
    worker_list = []
    for name, args, worker_env in workers:
        if name != "research":
            worker_list.append((name, args, worker_env))
            continue
        worker_env = worker_env | cfg
        # Reuse the already commissioned client when the base environment
        # does not include the optional locked Kafka extra.
        if find_spec("confluent_kafka") is None:
            local = root / ".local" / "research-kafka-acceptance"
            OwnerPilotReplayStore._safe_directory(local)
            OwnerPilotReplayStore._safe_directory(local / "confluent_kafka")
            worker_env["PYTHONPATH"] = pathsep.join((worker_env["PYTHONPATH"], str(local)))
        worker_list.append((name, args, worker_env))
    return primary | {"PRIMARY_API_ENV": api, "PRIMARY_WORKERS": tuple(worker_list)}
