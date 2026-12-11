"""Require a fresh, scoped readiness signal from each independent worker role."""

from alembic import op

revision = "0074_restricted_readiness"
down_revision = "0073_restricted_transport"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_worker_readiness (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            evaluating boolean NOT NULL,
            ready boolean NOT NULL,
            recorded_at timestamptz NOT NULL,
            PRIMARY KEY (workspace_id,project_id,evaluating),
            FOREIGN KEY (workspace_id,project_id) REFERENCES ar.projects(workspace_id,id)
        );
        ALTER TABLE ar.restricted_worker_readiness ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_worker_readiness FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_readiness_function_scope ON ar.restricted_worker_readiness TO CURRENT_USER
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_worker_readiness FROM PUBLIC;

        CREATE FUNCTION ar.record_restricted_readiness(w uuid,p uuid,evaluating_role boolean,ready_flag boolean)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR evaluating_role IS NULL OR ready_flag IS NULL
                OR NOT pg_has_role(session_user, (CASE WHEN evaluating_role THEN 'ar_evaluator'
                                                          ELSE 'ar_execution' END)::name, 'MEMBER')
                OR NOT ar.sandbox_scope_active(w,p)
            THEN RETURN false; END IF;
            INSERT INTO ar.restricted_worker_readiness (workspace_id,project_id,evaluating,ready,recorded_at)
            VALUES (w,p,evaluating_role,ready_flag,clock_timestamp())
            ON CONFLICT (workspace_id,project_id,evaluating)
            DO UPDATE SET ready=EXCLUDED.ready, recorded_at=EXCLUDED.recorded_at;
            RETURN true;
        END;
        $$;
        CREATE FUNCTION ar.restricted_runtime_ready(w uuid,p uuid)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT w = ar.workspace_context() AND ar.sandbox_scope_active(w,p) AND (
                SELECT count(*) = 2 FROM ar.restricted_worker_readiness
                WHERE (workspace_id,project_id) = (w,p) AND ready
                    AND recorded_at > clock_timestamp() - interval '35 seconds'
            )
        $$;
        REVOKE ALL ON FUNCTION ar.record_restricted_readiness(uuid,uuid,boolean,boolean),
            ar.restricted_runtime_ready(uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.record_restricted_readiness(uuid,uuid,boolean,boolean)
            TO ar_execution, ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.restricted_runtime_ready(uuid,uuid) TO ar_control;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.record_restricted_readiness(uuid,uuid,boolean,boolean), ar.restricted_runtime_ready(uuid,uuid);
        DROP TABLE ar.restricted_worker_readiness;
    """)
