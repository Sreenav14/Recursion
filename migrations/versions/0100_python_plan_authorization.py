"""Durable owner budget consent and readiness-gated same-plan automatic resume."""
from alembic import op

revision = "0100_python_plan_authorization"
down_revision = "0099_python_plan_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE ar.python_plan_authorizations (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL, model_runtime_sha256 ar.sha256 NOT NULL,
        authorized_by uuid NOT NULL REFERENCES ar.users(id),
        model_budget jsonb NOT NULL CHECK (jsonb_typeof(model_budget)='object'
            AND octet_length(model_budget::text)<=2048 AND model_budget ?& ARRAY[
              'max_spend_micros','max_tokens','max_calls','max_iterations'
            ]
            AND model_budget->'max_spend_micros'='0'::jsonb
            AND jsonb_typeof(model_budget->'max_calls')='number'
            AND (model_budget->>'max_calls')::integer BETWEEN 4 AND 6
            AND jsonb_typeof(model_budget->'max_tokens')='number'
            AND (model_budget->>'max_tokens')::integer BETWEEN 512 AND 24000
            AND jsonb_typeof(model_budget->'max_iterations')='number'
            AND (model_budget->>'max_iterations')::integer BETWEEN 0 AND 1),
        authorized_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        expires_at timestamptz NOT NULL DEFAULT (clock_timestamp()+interval '24 hours'),
        CHECK (expires_at>authorized_at AND expires_at<=authorized_at+interval '24 hours 1 second'),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        UNIQUE(workspace_id,project_id,plan_id,plan_sha256),
        FOREIGN KEY(workspace_id,project_id,plan_id,plan_sha256)
          REFERENCES ar.python_plan_review_requests(workspace_id,project_id,plan_id,plan_sha256)
    );
    CREATE TABLE ar.python_plan_authorization_revocations (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL, revoked_by uuid NOT NULL REFERENCES ar.users(id),
        revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        FOREIGN KEY(workspace_id,project_id,plan_id,plan_sha256)
          REFERENCES ar.python_plan_authorizations(workspace_id,project_id,plan_id,plan_sha256)
    );
    ALTER TABLE ar.python_plan_authorizations ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_authorizations FORCE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_authorization_revocations ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_authorization_revocations FORCE ROW LEVEL SECURITY;
    CREATE POLICY plan_authorization_metadata ON ar.python_plan_authorizations TO CURRENT_USER
        USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE POLICY plan_revocation_metadata ON ar.python_plan_authorization_revocations TO CURRENT_USER
        USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE POLICY plan_authorization_control_read ON ar.python_plan_authorizations FOR SELECT TO ar_control
        USING (workspace_id=ar.workspace_context());
    CREATE POLICY plan_revocation_control_read ON ar.python_plan_authorization_revocations FOR SELECT TO ar_control
        USING (workspace_id=ar.workspace_context());
    CREATE POLICY plan_authorization_owner_insert ON ar.python_plan_authorizations FOR INSERT TO ar_control
        WITH CHECK (workspace_id=ar.workspace_context()
          AND authorized_by=nullif(current_setting('app.user_id',true),'')::uuid
          AND EXISTS (SELECT FROM ar.memberships m WHERE m.workspace_id=python_plan_authorizations.workspace_id
                      AND m.user_id=python_plan_authorizations.authorized_by AND m.role='owner'));
    CREATE POLICY plan_revocation_owner_insert ON ar.python_plan_authorization_revocations FOR INSERT TO ar_control
        WITH CHECK (workspace_id=ar.workspace_context()
          AND revoked_by=nullif(current_setting('app.user_id',true),'')::uuid
          AND EXISTS (SELECT FROM ar.memberships m WHERE m.workspace_id=python_plan_authorization_revocations.workspace_id
                      AND m.user_id=python_plan_authorization_revocations.revoked_by AND m.role='owner'));
    CREATE TRIGGER immutable_python_plan_authorization BEFORE UPDATE OR DELETE ON ar.python_plan_authorizations
        FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    CREATE TRIGGER immutable_python_plan_authorization_revocation BEFORE UPDATE OR DELETE ON ar.python_plan_authorization_revocations
        FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    REVOKE ALL ON ar.python_plan_authorizations,ar.python_plan_authorization_revocations FROM PUBLIC;
    GRANT SELECT, INSERT ON ar.python_plan_authorizations,ar.python_plan_authorization_revocations TO ar_control;

    CREATE FUNCTION ar.next_authorized_python_plan(w uuid,p uuid,model_pin text)
    RETURNS TABLE (plan_id uuid, plan_sha256 text, plan_revision bigint, actor uuid, model_budget jsonb)
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT a.plan_id,a.plan_sha256::text,(i.plan->>'revision')::bigint,a.authorized_by,a.model_budget
        FROM ar.python_plan_authorizations a
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(w,p,a.plan_id,a.plan_sha256)
        JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(w,a.authorized_by) AND m.role='owner'
        JOIN ar.users u ON u.id=a.authorized_by AND u.disabled_at IS NULL
        JOIN ar.python_plan_review_decisions d ON
            (d.workspace_id,d.project_id,d.plan_id,d.plan_sha256)=(w,p,a.plan_id,a.plan_sha256)
        CROSS JOIN LATERAL (SELECT ar.approved_execution_profile(w,p,d.profile,d.profile_revision) metadata) approved
        JOIN ar.object_worker_readiness runner
          ON (runner.workspace_id,runner.project_id,runner.runtime_version,runner.image_digest)
            =(w,p,approved.metadata->>'runtime_version',approved.metadata->>'image_digest')
        JOIN ar.object_worker_readiness evaluator
          ON (evaluator.workspace_id,evaluator.project_id,evaluator.runtime_version,evaluator.image_digest)
            =(w,p,approved.metadata->>'runtime_version',approved.metadata->>'image_digest')
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND ar.sandbox_scope_active(w,p)
          AND (a.workspace_id,a.project_id,a.model_runtime_sha256)=(w,p,model_pin)
          AND a.expires_at>clock_timestamp()
          AND i.plan->'python_evaluation_draft'='true'::jsonb
          AND d.status='approved' AND approved.metadata->>'contract_sha256'=d.contract_sha256
          AND runner.ready AND evaluator.ready AND NOT runner.evaluating AND evaluator.evaluating
          AND runner.reported_by<>evaluator.reported_by
          AND least(runner.recorded_at,evaluator.recorded_at)>clock_timestamp()-interval '35 seconds'
          AND EXISTS (SELECT FROM ar.worker_health h WHERE (h.workspace_id,h.project_id)=(w,p)
                 AND h.capability='objective_model' AND h.state='ready' AND h.expires_at>clock_timestamp())
          AND NOT EXISTS (SELECT FROM ar.python_plan_authorization_revocations x
                 WHERE (x.workspace_id,x.project_id,x.plan_id)=(w,p,a.plan_id))
          AND NOT EXISTS (SELECT FROM ar.research_intakes n WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,a.plan_id))
          AND NOT EXISTS (SELECT FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,a.plan_id))
        ORDER BY a.authorized_at,a.plan_id LIMIT 1
    $$;
    CREATE FUNCTION ar.python_project_has_review_profile(w uuid,p uuid)
    RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND ar.sandbox_scope_active(w,p) AND EXISTS (
            SELECT FROM ar.execution_profiles e
            WHERE (e.workspace_id,e.project_id)=(w,p)
              AND e.execution_adapter='research-python-v2' AND e.evaluator_adapter='numeric-metrics'
              AND ar.approved_execution_profile(w,p,e.profile,e.revision) IS NOT NULL
          ),false)
    $$;
    REVOKE ALL ON FUNCTION ar.next_authorized_python_plan(uuid,uuid,text),
        ar.python_project_has_review_profile(uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.next_authorized_python_plan(uuid,uuid,text),
        ar.python_project_has_review_profile(uuid,uuid) TO ar_control;
    """)


def downgrade():
    op.execute("""
    DROP FUNCTION ar.next_authorized_python_plan(uuid,uuid,text),
        ar.python_project_has_review_profile(uuid,uuid);
    DROP TABLE ar.python_plan_authorization_revocations,ar.python_plan_authorizations;
    """)
