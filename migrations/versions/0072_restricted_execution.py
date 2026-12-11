"""Persist bounded objective experiment admissions separately from prior reports."""

from alembic import op

revision = "0072_restricted_execution"
down_revision = "0071_confirmation_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_execution_bindings (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            plan_sha256 ar.sha256 NOT NULL,
            baseline_version ar.sha256 NOT NULL,
            candidate_version ar.sha256 NOT NULL,
            feature_names text[] NOT NULL CHECK (
                feature_names::text ~ '^\\{[A-Za-z_][A-Za-z0-9_]{0,63}(,[A-Za-z_][A-Za-z0-9_]{0,63}){0,7}\\}$'),
            input_sha256 ar.sha256 NOT NULL,
            evaluation_sha256 ar.sha256 NOT NULL,
            runtime_version text NOT NULL CHECK (length(runtime_version) BETWEEN 1 AND 128),
            image_digest text NOT NULL CHECK (image_digest ~ '^sha256:[0-9a-f]{64}$'),
            max_seconds smallint NOT NULL CHECK (max_seconds BETWEEN 10 AND 600),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, plan_id, id),
            UNIQUE (workspace_id, project_id, plan_id, candidate_version),
            FOREIGN KEY (workspace_id, project_id, plan_id) REFERENCES ar.research_runs,
            CHECK (baseline_version <> candidate_version)
        );
        ALTER TABLE ar.restricted_execution_bindings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_bindings FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_binding_read ON ar.restricted_execution_bindings
            FOR SELECT TO ar_control, ar_evaluator, CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_binding_record ON ar.restricted_execution_bindings
            FOR INSERT TO ar_evaluator WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_execution_bindings FROM PUBLIC;
        GRANT SELECT ON ar.restricted_execution_bindings TO ar_control, ar_evaluator;
        GRANT INSERT ON ar.restricted_execution_bindings TO ar_evaluator;

        CREATE TABLE ar.restricted_execution_phases (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            approved_by uuid NOT NULL REFERENCES ar.users(id),
            execution_job_id uuid NOT NULL,
            created_at timestamptz NOT NULL,
            deadline timestamptz NOT NULL,
            PRIMARY KEY (workspace_id, project_id, plan_id),
            UNIQUE (workspace_id, project_id, execution_job_id),
            FOREIGN KEY (workspace_id, project_id, plan_id, comparison_id)
                REFERENCES ar.restricted_execution_bindings,
            FOREIGN KEY (workspace_id, project_id, execution_job_id) REFERENCES ar.jobs,
            CHECK (deadline > created_at AND deadline <= created_at + interval '600 seconds')
        );
        ALTER TABLE ar.restricted_execution_phases ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_phases FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_phase_read ON ar.restricted_execution_phases
            FOR SELECT TO ar_control, CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_phase_create ON ar.restricted_execution_phases
            FOR INSERT TO ar_control WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_execution_phases FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.restricted_execution_phases TO ar_control;

        CREATE FUNCTION ar.enforce_restricted_execution_job() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF NEW.job_type = 'restricted_candidate_execute' AND NEW.status IN ('running', 'succeeded')
                AND NOT EXISTS (
                    SELECT FROM ar.restricted_execution_phases phase
                    JOIN ar.research_runs r USING (workspace_id, project_id, plan_id)
                    JOIN ar.restricted_execution_bindings b
                      ON (phase.workspace_id, phase.project_id, phase.plan_id, phase.comparison_id)
                         = (b.workspace_id, b.project_id, b.plan_id, b.id)
                    JOIN ar.research_intakes intake
                      ON (r.workspace_id, r.project_id, r.plan_id) = (intake.workspace_id, intake.project_id, intake.id)
                    WHERE (phase.workspace_id, phase.project_id, phase.execution_job_id)
                        = (NEW.workspace_id, NEW.project_id, NEW.id)
                        AND r.control_state = 'running' AND r.objective_review
                        AND b.plan_sha256 = r.plan_sha256 AND b.plan_sha256 = intake.plan_sha256
                        AND NEW.payload = jsonb_build_object('comparison_id', b.id)
                        AND NEW.max_attempts = 1
                        AND phase.deadline <= phase.created_at + make_interval(secs => b.max_seconds)
                        AND ar.sandbox_scope_active(NEW.workspace_id, NEW.project_id)
                        AND phase.deadline > clock_timestamp()
                        AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                            WHERE (successor.workspace_id, successor.project_id, successor.supersedes_plan_id)
                                = (r.workspace_id, r.project_id, r.plan_id))
                )
            THEN
                RAISE EXCEPTION 'restricted execution phase is not active' USING ERRCODE = '57014';
            END IF;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.enforce_restricted_execution_job() FROM PUBLIC;
        CREATE TRIGGER restricted_execution_job_guard BEFORE UPDATE OF status ON ar.jobs
            FOR EACH ROW EXECUTE FUNCTION ar.enforce_restricted_execution_job();
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_execution_phases, ar.restricted_execution_bindings IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_execution_phases NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_bindings NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_execution_phases)
                OR EXISTS (SELECT FROM ar.restricted_execution_bindings) THEN
                RAISE EXCEPTION 'retain restricted execution history before downgrading';
            END IF;
        END $$;
        DROP TRIGGER restricted_execution_job_guard ON ar.jobs;
        DROP FUNCTION ar.enforce_restricted_execution_job();
        DROP TABLE ar.restricted_execution_phases, ar.restricted_execution_bindings;
    """)
