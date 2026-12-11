"""Keep object-backed UI admission gated by separate, scoped v2 worker signals."""

from alembic import op

revision = "0083_object_ui_admission"
down_revision = "0082_object_result_handoff"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.object_worker_readiness (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            runtime_version text NOT NULL CHECK (runtime_version ~ '^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$'),
            image_digest text NOT NULL CHECK (image_digest ~ '^sha256:[0-9a-f]{64}$'),
            evaluating boolean NOT NULL,
            ready boolean NOT NULL,
            reported_by name NOT NULL,
            recorded_at timestamptz NOT NULL,
            PRIMARY KEY (workspace_id,project_id,runtime_version,image_digest,evaluating),
            FOREIGN KEY (workspace_id,project_id) REFERENCES ar.projects(workspace_id,id)
        );
        ALTER TABLE ar.object_worker_readiness ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.object_worker_readiness FORCE ROW LEVEL SECURITY;
        CREATE POLICY object_readiness_definer_scope ON ar.object_worker_readiness TO CURRENT_USER
            USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
        REVOKE ALL ON ar.object_worker_readiness FROM PUBLIC;

        CREATE FUNCTION ar.record_object_readiness(w uuid,p uuid,evaluating_role boolean,ready_flag boolean,
            runtime_pin text,image_pin text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR evaluating_role IS NULL OR ready_flag IS NULL
                OR runtime_pin IS NULL OR runtime_pin !~ '^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$'
                OR image_pin IS NULL OR image_pin !~ '^sha256:[0-9a-f]{64}$'
                OR NOT pg_has_role(session_user,(CASE WHEN evaluating_role THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
                OR NOT ar.sandbox_scope_active(w,p)
            THEN RETURN false; END IF;
            INSERT INTO ar.object_worker_readiness (workspace_id,project_id,runtime_version,image_digest,
                evaluating,ready,reported_by,recorded_at)
            VALUES (w,p,runtime_pin,image_pin,evaluating_role,ready_flag,session_user,clock_timestamp())
            ON CONFLICT (workspace_id,project_id,runtime_version,image_digest,evaluating)
            DO UPDATE SET ready=EXCLUDED.ready,reported_by=EXCLUDED.reported_by,recorded_at=EXCLUDED.recorded_at;
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.object_runtime_ready(w uuid,p uuid,plan uuid,comparison uuid)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT coalesce(w=ar.workspace_context() AND EXISTS (
                SELECT FROM ar.restricted_execution_bindings b
                JOIN ar.object_worker_readiness runner
                  ON (runner.workspace_id,runner.project_id,runner.runtime_version,runner.image_digest)
                      =(b.workspace_id,b.project_id,b.runtime_version,b.image_digest)
                JOIN ar.object_worker_readiness evaluator
                  ON (evaluator.workspace_id,evaluator.project_id,evaluator.runtime_version,evaluator.image_digest)
                      =(b.workspace_id,b.project_id,b.runtime_version,b.image_digest)
                WHERE (b.workspace_id,b.project_id,b.plan_id,b.id)=(w,p,$3,$4)
                    AND b.execution_profile='research-python-v2'
                    AND runner.ready AND evaluator.ready AND NOT runner.evaluating AND evaluator.evaluating
                    AND runner.reported_by<>evaluator.reported_by
                    AND least(runner.recorded_at,evaluator.recorded_at)>clock_timestamp()-interval '35 seconds'
                    AND ar.object_profiles_live(w,p,$3,$4)
            ),false)
        $$;

        CREATE FUNCTION ar.object_ui_candidate(w uuid,p uuid,plan uuid,version_sha256 text)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            matches integer;
            identified uuid;
            candidate_version text;
        BEGIN
            IF w IS NULL OR p IS NULL OR $3 IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR NOT ar.sandbox_scope_active(w,p) THEN RETURN NULL; END IF;
            IF NOT EXISTS (
                SELECT FROM ar.object_research_bindings n WHERE (n.workspace_id,n.project_id,n.plan_id)=(w,p,$3)
            ) THEN RETURN NULL; END IF;
            SELECT count(*),(array_agg(b.id ORDER BY b.id))[1],
                   (array_agg(b.candidate_version ORDER BY b.id))[1]
            INTO matches,identified,candidate_version
            FROM ar.object_research_bindings n JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(n.workspace_id,n.project_id,n.plan_id,n.comparison_id)
            WHERE (n.workspace_id,n.project_id,n.plan_id)=(w,p,$3) AND b.execution_profile='research-python-v2'
                AND (version_sha256 IS NULL OR b.candidate_version=version_sha256)
                AND ar.object_admission_pins(w,p,$3,b.id) IS NOT NULL;
            IF matches=0 THEN RETURN jsonb_build_object('status','blocked','reason','object_workspace_not_approved');
            ELSIF matches<>1 THEN RETURN jsonb_build_object('status','blocked','reason','object_candidate_ambiguous');
            ELSIF NOT ar.object_runtime_ready(w,p,$3,identified) THEN
                RETURN jsonb_build_object('status','blocked','reason','object_runtime_not_ready',
                    'workspace_version_sha256',candidate_version,'comparison_id',identified);
            END IF;
            RETURN jsonb_build_object('status','eligible','workspace_version_sha256',candidate_version,
                'comparison_id',identified);
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.record_object_readiness(uuid,uuid,boolean,boolean,text,text),
            ar.object_runtime_ready(uuid,uuid,uuid,uuid),ar.object_ui_candidate(uuid,uuid,uuid,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.record_object_readiness(uuid,uuid,boolean,boolean,text,text) TO ar_execution,ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.object_runtime_ready(uuid,uuid,uuid,uuid),
            ar.object_ui_candidate(uuid,uuid,uuid,text) TO ar_control;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.object_ui_candidate(uuid,uuid,uuid,text),ar.object_runtime_ready(uuid,uuid,uuid,uuid),
            ar.record_object_readiness(uuid,uuid,boolean,boolean,text,text);
        DROP TABLE ar.object_worker_readiness;
    """)
