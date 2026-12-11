"""Show why the exact independently owned evaluation review is still pending."""
from alembic import op

revision = "0097_python_review_status"
down_revision = "0096_exec_manifest_publish"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE ar.python_review_status (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL,
        reason text NOT NULL CHECK (reason IN (
            'object_review_policy_missing','object_review_runtime_unapproved',
            'object_review_baseline_unavailable','object_review_candidate_unapproved',
            'object_review_candidate_ambiguous','object_review_pins_invalid',
            'object_review_binding_pending'
        )),
        observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (workspace_id,project_id,plan_id),
        FOREIGN KEY (workspace_id,project_id,plan_id) REFERENCES ar.research_runs
    );
    ALTER TABLE ar.python_review_status ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_review_status FORCE ROW LEVEL SECURITY;
    CREATE POLICY scope_review_status ON ar.python_review_status TO CURRENT_USER
        USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    REVOKE ALL ON ar.python_review_status FROM PUBLIC;

    CREATE FUNCTION ar.note_python_review_status(w uuid,p uuid,plan uuid,digest text,code text)
    RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    BEGIN
        IF w IS DISTINCT FROM ar.workspace_context()
            OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
            OR NOT ar.sandbox_scope_active(w,p)
            OR NOT EXISTS (
                SELECT FROM ar.pending_python_evaluation_intents(w,p,8) pending
                WHERE (pending.plan_id,pending.plan_sha256)=(plan,digest)
            )
        THEN RETURN false; END IF;
        INSERT INTO ar.python_review_status AS previous (workspace_id,project_id,plan_id,plan_sha256,reason)
        VALUES(w,p,plan,digest,code)
        ON CONFLICT (workspace_id,project_id,plan_id)
        DO UPDATE SET reason=EXCLUDED.reason, observed_at=clock_timestamp()
        WHERE previous.plan_sha256=EXCLUDED.plan_sha256 AND previous.reason<>EXCLUDED.reason;
        RETURN true;
    END $$;

    CREATE FUNCTION ar.read_python_review_status(w uuid,p uuid,plan uuid,digest text)
    RETURNS text LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT s.reason FROM ar.python_review_status s
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND ar.sandbox_scope_active(w,p)
          AND (s.workspace_id,s.project_id,s.plan_id,s.plan_sha256)=(w,p,plan,digest)
    $$;
    REVOKE ALL ON FUNCTION ar.note_python_review_status(uuid,uuid,uuid,text,text) FROM PUBLIC;
    REVOKE ALL ON FUNCTION ar.read_python_review_status(uuid,uuid,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.note_python_review_status(uuid,uuid,uuid,text,text) TO ar_evaluator;
    GRANT EXECUTE ON FUNCTION ar.read_python_review_status(uuid,uuid,uuid,text) TO ar_control;
    """)


def downgrade():
    op.execute("""
    DROP FUNCTION ar.read_python_review_status(uuid,uuid,uuid,text);
    DROP FUNCTION ar.note_python_review_status(uuid,uuid,uuid,text,text);
    DROP TABLE ar.python_review_status;
    """)
