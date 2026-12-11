"""Retain one bounded adaptive decision without amending an approved report."""

from alembic import op

revision = "0076_restricted_feedback"
down_revision = "0075_restricted_auto_admission"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_feedback (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            baseline_receipt_sha256 ar.sha256 NOT NULL,
            candidate_receipt_sha256 ar.sha256 NOT NULL,
            action text NOT NULL CHECK (action IN ('confirmation_needed', 'retain_baseline', 'revision_proposed')),
            reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 80),
            proposal jsonb,
            program_sha256 ar.sha256,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,plan_id),
            FOREIGN KEY (workspace_id,project_id,plan_id) REFERENCES ar.restricted_execution_phases,
            FOREIGN KEY (workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.restricted_execution_bindings,
            CHECK ((proposal IS NOT NULL) = (action = 'revision_proposed')),
            CHECK ((program_sha256 IS NOT NULL) = (proposal IS NOT NULL)),
            CHECK (proposal IS NULL OR (jsonb_typeof(proposal) = 'object' AND octet_length(proposal::text) <= 42000)),
            CHECK (baseline_receipt_sha256 <> candidate_receipt_sha256)
        );
        ALTER TABLE ar.restricted_feedback ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_feedback FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_restricted_feedback ON ar.restricted_feedback TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_feedback FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.restricted_feedback TO ar_control;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_feedback IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_feedback NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_feedback) THEN
                RAISE EXCEPTION 'retain adaptive feedback history before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.restricted_feedback;
    """)

