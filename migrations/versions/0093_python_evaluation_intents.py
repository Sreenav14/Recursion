"""Expose pending Python review inputs only to the scoped evaluator."""
from alembic import op

revision = "0093_python_evaluation_intents"
down_revision = "0092_object_model_feedback"
branch_labels = None
depends_on = None

_SIGNATURES = (
    "ar.pending_python_evaluation_intents(uuid,uuid,integer)",
    "ar.python_approved_profiles_for_manifest(uuid,uuid,text)",
)

_PENDING = """
CREATE FUNCTION ar.pending_python_evaluation_intents(w uuid,p uuid,batch_size integer)
RETURNS TABLE (plan_id uuid, plan_sha256 text, proposal jsonb, manifests jsonb)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT r.plan_id, r.plan_sha256::text, draft.value, retained.manifests
    FROM ar.research_runs r
    JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
    JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(w,p,r.plan_id)
    JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(w,p,r.investigation_job_id)
    JOIN ar.jobs criteria ON (criteria.workspace_id,criteria.project_id,criteria.id)=(w,p,r.experiment_job_id)
    CROSS JOIN LATERAL (
        SELECT r.investigation_evidence#>'{proposal,python_evaluation_proposal}' AS value,
               r.investigation_evidence->'experimental_workspaces' AS workspaces,
               r.investigation_evidence#>'{objective_completeness,workspaces}' AS checks
    ) draft
    CROSS JOIN LATERAL (
        SELECT jsonb_agg(m.value ORDER BY m.ordinality) AS manifests
        FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(draft.workspaces)='array' THEN
                CASE WHEN jsonb_array_length(draft.workspaces) BETWEEN 1 AND 12 THEN draft.workspaces END
            END) WITH ORDINALITY m(value,ordinality)
        WHERE jsonb_typeof(m.value)='object'
          AND octet_length(m.value::text) BETWEEN 2 AND 48000
          AND m.value->>'version_sha256' ~ '^[0-9a-f]{64}$'
          AND m.value->>'workspace_sha256' ~ '^[0-9a-f]{64}$'
          AND m.value->>'execution_status'='awaiting_isolated_runner'
          AND (SELECT count(*)=1 AND bool_and(
                        c.value->>'status'='ready_for_admission_review'
                        AND c.value->>'specialist_id'=m.value->>'specialist_id')
               FROM jsonb_array_elements(
                   CASE WHEN jsonb_typeof(draft.checks)='array' THEN
                       CASE WHEN jsonb_array_length(draft.checks) BETWEEN 1 AND 12 THEN draft.checks END
                   END) c(value)
               WHERE c.value->>'workspace_version_sha256'=m.value->>'version_sha256')
    ) retained
    WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
      AND ar.sandbox_scope_active(w,p) AND (r.workspace_id,r.project_id)=(w,p)
      AND r.objective_review AND r.control_state='running' AND r.stage_limit=4
      AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
      AND a.deadline>clock_timestamp()+interval '10 seconds'
      AND i.plan_sha256=r.plan_sha256
      AND i.plan->'python_evaluation_draft'='true'::jsonb
      AND i.plan->'generate_workspace'='true'::jsonb
      AND i.plan->'require_objective_completeness'='true'::jsonb
      AND j.job_type='repository_fixture_investigation' AND j.status='succeeded'
      AND j.lease_owner IS NULL AND j.lease_until IS NULL
      AND criteria.job_type='repository_fixture_experiment' AND criteria.status='succeeded'
      AND criteria.lease_owner IS NULL AND criteria.lease_until IS NULL
      AND j.payload->'automatic_restricted_execution'='true'::jsonb
      AND j.payload->>'model_execution'='local_development'
      AND r.investigation_evidence->>'review_kind'='live_objective_study'
      AND r.investigation_evidence#>'{objective_completeness,version}'='1'::jsonb
      AND jsonb_typeof(draft.value)='object'
      AND octet_length(draft.value::text) BETWEEN 2 AND 4096
      AND draft.value ?& ARRAY['dataset','reference_baseline','resource_profile','metric','k',
                               'minimum_improvement','workload']
      AND draft.value - ARRAY['dataset','reference_baseline','resource_profile','metric','k',
                              'minimum_improvement','workload','runtime_request'] = '{}'::jsonb
      AND retained.manifests IS NOT NULL
      AND NOT EXISTS (SELECT FROM ar.research_intakes n
          WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,r.plan_id))
      AND NOT EXISTS (SELECT FROM ar.object_research_bindings e
          WHERE (e.workspace_id,e.project_id,e.plan_id)=(w,p,r.plan_id))
      AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases f
          WHERE (f.workspace_id,f.project_id,f.plan_id)=(w,p,r.plan_id))
    ORDER BY a.deadline,r.plan_id
    LIMIT CASE WHEN batch_size BETWEEN 1 AND 8 THEN batch_size ELSE 0 END
$$;
"""

_PROFILES = """
CREATE FUNCTION ar.python_approved_profiles_for_manifest(w uuid,p uuid,manifest_sha text)
RETURNS SETOF jsonb LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT (
        SELECT jsonb_object_agg(field.key,field.value) FROM jsonb_each(approved.metadata) field
        WHERE field.key IN ('profile','revision','contract_sha256','workspace_manifest_id','workspace_manifest_sha256',
            'environment_id','environment_sha256','dataset_id','dataset_version_id','dataset_manifest_sha256',
            'development_split_id','development_split_sha256','execution_adapter','runtime_version','image_digest',
            'evaluator_adapter','evaluator_version','output_schema_sha256','max_seconds','max_memory_mib',
            'max_disk_mib','max_cpus','max_output_bytes')
    )
    FROM ar.execution_profiles registered
    CROSS JOIN LATERAL (
        SELECT ar.approved_execution_profile(w,p,registered.profile,registered.revision) AS metadata
    ) approved
    WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
      AND ar.sandbox_scope_active(w,p) AND (registered.workspace_id,registered.project_id)=(w,p)
      AND manifest_sha ~ '^[0-9a-f]{64}$' AND registered.workspace_manifest_sha256=manifest_sha
      AND registered.execution_adapter='research-python-v2'
      AND registered.evaluator_adapter='numeric-metrics'
      AND approved.metadata IS NOT NULL
    ORDER BY registered.profile,registered.revision
    LIMIT 2
$$;
"""



_BASELINE_TABLE = """
CREATE TABLE ar.external_object_baselines (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    plan_id uuid NOT NULL,
    initial_comparison_id uuid NOT NULL,
    version_sha256 ar.sha256 NOT NULL,
    contract_sha256 ar.sha256 NOT NULL,
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object' AND octet_length(manifest::text)<=48000),
    PRIMARY KEY(workspace_id,project_id,plan_id),
    FOREIGN KEY(workspace_id,project_id,plan_id,initial_comparison_id) REFERENCES ar.object_research_bindings
);
ALTER TABLE ar.external_object_baselines ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.external_object_baselines FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped_external_baseline ON ar.external_object_baselines TO CURRENT_USER
    USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
CREATE TRIGGER immutable_external_object_baseline BEFORE UPDATE OR DELETE ON ar.external_object_baselines
    FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
REVOKE ALL ON ar.external_object_baselines FROM PUBLIC;

CREATE FUNCTION ar.external_object_baseline_manifest(w uuid,p uuid,plan uuid,version_pin text,profile_pin text)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT e.manifest FROM ar.external_object_baselines e
    WHERE w=ar.workspace_context() AND ar.sandbox_scope_active(w,p)
      AND (e.workspace_id,e.project_id,e.plan_id,e.version_sha256,e.contract_sha256)=(w,p,$3,version_pin,profile_pin)
$$;
REVOKE ALL ON FUNCTION ar.external_object_baseline_manifest(uuid,uuid,uuid,text,text) FROM PUBLIC;

CREATE FUNCTION ar.object_uses_external_baseline(w uuid,p uuid,plan uuid,comparison uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
      AND EXISTS (
        SELECT FROM ar.restricted_execution_bindings b
        JOIN ar.object_research_bindings o ON (o.workspace_id,o.project_id,o.plan_id,o.comparison_id)
            =(b.workspace_id,b.project_id,b.plan_id,b.id)
        WHERE (b.workspace_id,b.project_id,b.plan_id,b.id)=(w,p,$3,$4)
          AND ar.external_object_baseline_manifest(w,p,$3,b.baseline_version,o.baseline_contract_sha256) IS NOT NULL
          AND ar.object_profiles_live(w,p,$3,$4)
    ), false)
$$;
REVOKE ALL ON FUNCTION ar.object_uses_external_baseline(uuid,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.object_uses_external_baseline(uuid,uuid,uuid,uuid) TO ar_control;
"""

_BIND_SIGNATURE = "ar.bind_object_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea)"
_CLAIM_SIGNATURE = "ar.claim_object_research_original(uuid,uuid,text,integer,boolean)"
_REVISION_SIGNATURE = "ar.object_revision_context(uuid,uuid,uuid)"
_BIND_OLD = """IF 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=baseline_version)
                OR 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=candidate_version)
                OR NOT (approval.investigation_evidence->'experimental_workspaces' @> jsonb_build_array(
                    baseline_manifest,candidate_manifest))
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=baseline_manifest)
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=candidate_manifest)
            THEN RETURN false; END IF;"""
_BIND_NEW = """IF 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=candidate_version)
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=candidate_manifest)
            THEN RETURN false; END IF;
            IF reuse_external_baseline THEN
                IF NOT EXISTS (
                    SELECT FROM ar.restricted_auto_admissions a
                    JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(a.workspace_id,a.project_id,a.plan_id)
                    WHERE (a.workspace_id,a.project_id,a.plan_id)=(w,p,$3)
                      AND (a.plan_sha256,a.deadline,a.approved_by)=(approval.plan_sha256,approval.work_deadline,approval.approved_by)
                      AND a.deadline>clock_timestamp()+interval '10 seconds' AND approval.stage_limit=4
                      AND i.plan_sha256=approval.plan_sha256 AND i.plan->'python_evaluation_draft'='true'::jsonb
                      AND i.plan->'require_objective_completeness'='true'::jsonb
                ) OR EXISTS (
                    SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=baseline_version
                ) OR approval.investigation_evidence#>'{objective_completeness,version}' IS DISTINCT FROM '1'::jsonb
                  OR jsonb_typeof(approval.investigation_evidence#>'{objective_completeness,workspaces}') IS DISTINCT FROM 'array'
                THEN RETURN false; END IF;
                IF NOT (SELECT count(*)=1 AND coalesce(bool_and(c.value->>'status'='ready_for_admission_review'
                               AND c.value->>'specialist_id'=candidate_manifest->>'specialist_id'),false)
                          FROM jsonb_array_elements(approval.investigation_evidence#>'{objective_completeness,workspaces}') c(value)
                          WHERE c.value->>'workspace_version_sha256'=candidate_version)
                THEN RETURN false; END IF;
            ELSIF 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=baseline_version)
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=baseline_manifest)
            THEN RETURN false; END IF;"""
_BIND_PRE_RETURN = """(b->>'development_split_id')::uuid,sample_count,spec->>'metric',(spec->>'k')::integer);
            RETURN true;"""
_BIND_EXTERNAL_STORE = """(b->>'development_split_id')::uuid,sample_count,spec->>'metric',(spec->>'k')::integer);
            IF reuse_external_baseline THEN
                INSERT INTO ar.external_object_baselines
                    (workspace_id,project_id,plan_id,initial_comparison_id,version_sha256,contract_sha256,manifest)
                VALUES (w,p,$3,$4,baseline_version,b->>'contract_sha256',baseline_manifest);
            END IF;
            RETURN true;"""
_BIND_IDEMPOTENT_OLD = """AND n.feature_object=feature AND n.case_object=cases AND previous.input_sha256=spec->>'input_sha256');"""
_BIND_IDEMPOTENT_NEW = """AND n.feature_object=feature AND n.case_object=cases AND previous.input_sha256=spec->>'input_sha256'
                        AND (NOT reuse_external_baseline OR EXISTS (
                            SELECT FROM ar.external_object_baselines x
                            WHERE (x.workspace_id,x.project_id,x.plan_id,x.initial_comparison_id)=(w,p,$3,$4)
                              AND (x.version_sha256,x.contract_sha256,x.manifest)=(baseline_version,b->>'contract_sha256',baseline_manifest)
                        )));"""
_BASELINE_CLAIM_OLD = """(SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=b.baseline_version LIMIT 1) AS baseline,"""
_BASELINE_CLAIM_NEW = """coalesce(
                    (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                     WHERE m->>'version_sha256'=b.baseline_version LIMIT 1),
                    ar.external_object_baseline_manifest(w,p,r.plan_id,b.baseline_version,n.baseline_contract_sha256)
                ) AS baseline,"""
_REVISION_OLD = """JOIN LATERAL jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') baseline
         ON baseline.value->>'version_sha256'=b.baseline_version"""
_REVISION_NEW = """JOIN LATERAL (
        SELECT m.value FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m(value)
            WHERE m.value->>'version_sha256'=b.baseline_version
        UNION ALL
        SELECT x.value FROM (
            SELECT ar.external_object_baseline_manifest(w,p,r.plan_id,b.baseline_version,env.baseline_contract_sha256) AS value
        ) x WHERE x.value IS NOT NULL
    ) baseline ON true"""
_FIELD = "candidate_version text;"
_FIELD_EXTERNAL = """candidate_version text;
            reuse_external_baseline boolean := coalesce(spec->'external_baseline'='true'::jsonb,false);"""
_PATCHES = (
    (_BIND_SIGNATURE, _FIELD, _FIELD_EXTERNAL),
    (_BIND_SIGNATURE, _BIND_OLD, _BIND_NEW),
    (_BIND_SIGNATURE, _BIND_PRE_RETURN, _BIND_EXTERNAL_STORE),
    (_BIND_SIGNATURE, _BIND_IDEMPOTENT_OLD, _BIND_IDEMPOTENT_NEW),
    (_CLAIM_SIGNATURE, _BASELINE_CLAIM_OLD, _BASELINE_CLAIM_NEW),
    (_REVISION_SIGNATURE, _REVISION_OLD, _REVISION_NEW),
)


def _redefine(signature, old, new):
    # CREATE OR REPLACE keeps the original owner, narrow ACLs and unrelated guards.
    # Normalize platform line endings; refuse every other predecessor change.
    start, end = "$before$" + old + "$before$", "$after$" + new + "$after$"
    op.execute(f"""
        DO $rewrite$
        DECLARE
            definition text := replace(pg_get_functiondef('{signature}'::regprocedure),chr(13)||chr(10),chr(10));
            original text := replace({start},chr(13)||chr(10),chr(10));
        BEGIN
            IF (char_length(definition)-char_length(replace(definition,original,'')))<>char_length(original)
            THEN RAISE EXCEPTION 'unexpected predecessor while updating {signature}'; END IF;
            EXECUTE replace(definition,original,replace({end},chr(13)||chr(10),chr(10)));
        END;
        $rewrite$
    """)


# Some existing clusters installed 0092 using a distinct admin role. Use the
# existing non-superuser binder owner for new definer functions and FORCE RLS
# tables, then use the invocation role only to replace the 0092 function in place.
_ROLE_KEY = "recursion.migration_0093_entry_role"


def _use_binder_owner(*, remember=False):
    if remember:
        op.execute(f"SELECT set_config('{_ROLE_KEY}',current_user,true)")
    op.execute(f"""
        SELECT set_config('role',pg_get_userbyid(proowner),true)
        FROM pg_proc WHERE oid='{_BIND_SIGNATURE}'::regprocedure
    """)


def _restore_invocation_role():
    op.execute(f"SELECT set_config('role',current_setting('{_ROLE_KEY}'),true)")


def _rewrite_with_owner_switch(*, downgrade=False):
    patches = reversed(_PATCHES) if downgrade else _PATCHES
    for signature, old, new in patches:
        if signature == _REVISION_SIGNATURE:
            _restore_invocation_role()
        _redefine(signature, new if downgrade else old, old if downgrade else new)
        if signature == _REVISION_SIGNATURE:
            _use_binder_owner()


def upgrade():
    _use_binder_owner(remember=True)
    op.execute(_BASELINE_TABLE)
    _rewrite_with_owner_switch()
    op.execute(_PENDING)
    op.execute(_PROFILES)
    signatures = ", ".join(_SIGNATURES)
    op.execute("REVOKE ALL ON FUNCTION " + signatures + " FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION " + signatures + " TO ar_evaluator")
    _restore_invocation_role()


def downgrade():
    _use_binder_owner(remember=True)
    op.execute("""ALTER TABLE ar.external_object_baselines NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.external_object_baselines) THEN
                RAISE EXCEPTION 'preserve bound external baseline and campaign history';
            END IF;
        END $$""")
    _rewrite_with_owner_switch(downgrade=True)
    op.execute("DROP FUNCTION " + ", ".join(_SIGNATURES))
    op.execute("""DROP FUNCTION ar.object_uses_external_baseline(uuid,uuid,uuid,uuid),
        ar.external_object_baseline_manifest(uuid,uuid,uuid,text,text);
        DROP TABLE ar.external_object_baselines;""")
    _restore_invocation_role()
