"""Gate automated local Python runtime approval to one owner-commissioned image."""
from alembic import op

revision = "0104_local_runtime_review"
down_revision = "0103_numeric_feature_receipts"
branch_labels = None
depends_on = None

SQL = """
CREATE TABLE ar.local_runtime_review_policy (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    source_workspace_id uuid NOT NULL,
    source_project_id uuid NOT NULL,
    runtime_sha256 ar.sha256 NOT NULL,
    target_workspace_id uuid NOT NULL REFERENCES ar.workspaces(id),
    approver name NOT NULL,
    requests_after timestamptz NOT NULL DEFAULT clock_timestamp()
    -- Source approval and revocation are checked under a lock on every decision.
);
REVOKE ALL ON TABLE ar.local_runtime_review_policy FROM PUBLIC;

CREATE FUNCTION ar.approve_local_python_runtime(w uuid,p uuid,plan_id uuid,plan_digest text,wanted text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp
AS $$
DECLARE policy ar.local_runtime_review_policy; source jsonb; creator name; target jsonb;
        previous_scope text := coalesce(current_setting('app.workspace_id',true),'');
BEGIN
    SELECT * INTO policy FROM ar.local_runtime_review_policy;
    IF NOT FOUND OR session_user IS DISTINCT FROM policy.approver
       OR w IS DISTINCT FROM policy.target_workspace_id
       OR wanted IS DISTINCT FROM policy.runtime_sha256
       OR plan_digest IS NULL OR plan_digest !~ '^[a-f0-9]{64}$'
       OR p IS NULL OR plan_id IS NULL THEN RETURN false; END IF;

    PERFORM set_config('app.workspace_id',policy.source_workspace_id::text,true);
    SELECT r.manifest INTO source
    FROM ar.runtime_revisions r
    JOIN ar.runtime_approvals a USING (workspace_id,project_id,runtime_sha256)
    WHERE (r.workspace_id,r.project_id,r.runtime_sha256)=
          (policy.source_workspace_id,policy.source_project_id,policy.runtime_sha256)
      AND NOT EXISTS (SELECT FROM ar.runtime_revocations v
                      WHERE (v.workspace_id,v.project_id,v.runtime_sha256)=
                            (r.workspace_id,r.project_id,r.runtime_sha256))
    FOR SHARE OF r;
    IF source IS NULL OR source->>'language' IS DISTINCT FROM 'python'
       OR source->>'platform' IS DISTINCT FROM 'linux/amd64'
       OR source->>'adapter' IS DISTINCT FROM 'research-python-v2'
       OR source->'dependencies' IS DISTINCT FROM '[]'::jsonb
       OR source->'dependency_roots' IS DISTINCT FROM '[]'::jsonb
       OR NOT coalesce(source->'capabilities' ? 'run',false)
       THEN PERFORM set_config('app.workspace_id',previous_scope,true); RETURN false; END IF;

    PERFORM set_config('app.workspace_id',w::text,true);
    IF NOT ar.sandbox_scope_active(w,p) OR NOT EXISTS (
        SELECT FROM ar.python_plan_review_requests q
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=
                                     (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)
        JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(q.workspace_id,q.requested_by) AND m.role='owner'
        WHERE (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(w,p,$3,plan_digest)
          AND q.requested_at>=policy.requests_after
          AND i.plan->'python_evaluation_draft'='true'::jsonb
          AND NOT EXISTS (SELECT FROM ar.research_intakes newer
                          WHERE (newer.workspace_id,newer.project_id,newer.supersedes_plan_id)=(w,p,$3))
          AND NOT EXISTS (SELECT FROM ar.python_plan_review_decisions d
                          WHERE (d.workspace_id,d.project_id,d.plan_id)=(w,p,$3))
          AND NOT EXISTS (SELECT FROM ar.research_runs run
                          WHERE (run.workspace_id,run.project_id,run.plan_id)=(w,p,$3))
    ) THEN PERFORM set_config('app.workspace_id',previous_scope,true); RETURN false; END IF;

    SELECT r.registered_by,r.manifest INTO creator,target
    FROM ar.runtime_revisions r
    WHERE (r.workspace_id,r.project_id,r.runtime_sha256)=(w,p,wanted)
    FOR UPDATE;
    IF creator IS NULL OR creator=session_user OR target IS DISTINCT FROM source
       OR EXISTS (SELECT FROM ar.runtime_revocations v
                  WHERE (v.workspace_id,v.project_id,v.runtime_sha256)=(w,p,wanted))
       THEN PERFORM set_config('app.workspace_id',previous_scope,true); RETURN false; END IF;
    INSERT INTO ar.runtime_approvals(workspace_id,project_id,runtime_sha256)
        VALUES(w,p,wanted) ON CONFLICT DO NOTHING;
    PERFORM set_config('app.workspace_id',previous_scope,true);
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION ar.approve_local_python_runtime(uuid,uuid,uuid,text,text) FROM PUBLIC;
"""


def upgrade():
    op.execute(SQL)


def downgrade():
    raise RuntimeError("Local runtime commissioning uses immutable approval history; restore the verified backup.")
