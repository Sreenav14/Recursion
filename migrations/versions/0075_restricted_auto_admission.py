"""Record opt-in to automatic restricted dispatch for new objective approvals."""

from alembic import op

revision = "0075_restricted_auto_admission"
down_revision = "0074_restricted_readiness"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_auto_admissions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            plan_sha256 ar.sha256 NOT NULL,
            approved_by uuid NOT NULL REFERENCES ar.users(id),
            max_execution_seconds smallint NOT NULL CHECK (max_execution_seconds BETWEEN 10 AND 600),
            approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            deadline timestamptz NOT NULL CHECK (deadline > approved_at),
            PRIMARY KEY (workspace_id, project_id, plan_id),
            FOREIGN KEY (workspace_id, project_id, plan_id) REFERENCES ar.research_runs
        );
        ALTER TABLE ar.restricted_auto_admissions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_auto_admissions FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_auto_admission_read ON ar.restricted_auto_admissions FOR SELECT TO ar_control
            USING (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_auto_admission_create ON ar.restricted_auto_admissions FOR INSERT TO ar_control
            WITH CHECK (
                workspace_id = ar.workspace_context() AND EXISTS (
                    SELECT FROM ar.research_runs r
                    JOIN ar.research_intakes intake
                        ON (r.workspace_id,r.project_id,r.plan_id)=(intake.workspace_id,intake.project_id,intake.id)
                    JOIN ar.jobs investigation
                        ON (r.workspace_id,r.project_id,r.investigation_job_id)
                            =(investigation.workspace_id,investigation.project_id,investigation.id)
                    JOIN ar.jobs criteria
                        ON (r.workspace_id,r.project_id,r.experiment_job_id)=(criteria.workspace_id,criteria.project_id,criteria.id)
                    WHERE (r.workspace_id,r.project_id,r.plan_id) =
                        (restricted_auto_admissions.workspace_id,restricted_auto_admissions.project_id,
                            restricted_auto_admissions.plan_id)
                        AND r.approved_at >= transaction_timestamp()
                        AND r.plan_sha256 = restricted_auto_admissions.plan_sha256
                        AND r.approved_by = restricted_auto_admissions.approved_by
                        AND r.work_deadline = restricted_auto_admissions.deadline
                        AND intake.plan_sha256 = r.plan_sha256 AND intake.plan->'generate_workspace' = 'true'::jsonb
                        AND r.objective_review AND r.control_state = 'running' AND r.stage_limit >= 3
                        AND r.investigation_evidence IS NULL AND r.experiment_evidence IS NULL
                        AND investigation.status='queued' AND criteria.status='queued'
                )
            );
        REVOKE ALL ON ar.restricted_auto_admissions FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.restricted_auto_admissions TO ar_control;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_auto_admissions IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_auto_admissions NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_auto_admissions) THEN
                RAISE EXCEPTION 'retain automatic admission approvals before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.restricted_auto_admissions;
    """)

