"""Append the terminal decision for a fenced second comparison."""
from alembic import op

revision = "0078_restricted_final_feedback"
down_revision = "0077_restricted_successor"
branch_labels = None
depends_on = None

def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_final_feedback (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            iteration smallint NOT NULL DEFAULT 2 CHECK (iteration = 2),
            action text NOT NULL CHECK (action IN ('confirmation_needed','retain_baseline')),
            reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 80),
            baseline_receipt_sha256 ar.sha256 NOT NULL,
            candidate_receipt_sha256 ar.sha256 NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,plan_id),
            FOREIGN KEY (workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.restricted_execution_bindings,
            FOREIGN KEY (workspace_id,project_id,plan_id,iteration) REFERENCES ar.restricted_execution_phases
        );
        ALTER TABLE ar.restricted_final_feedback ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_final_feedback FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_final_feedback ON ar.restricted_final_feedback TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_final_feedback FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.restricted_final_feedback TO ar_control;
    """)

def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_final_feedback IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_final_feedback NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_final_feedback) THEN
                RAISE EXCEPTION 'preserve terminal feedback evidence before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.restricted_final_feedback;
    """)

