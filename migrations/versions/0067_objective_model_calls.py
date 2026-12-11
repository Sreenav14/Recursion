"""Record irreversible model admissions against a scoped research plan."""

from alembic import op

revision = "0067_objective_model_calls"
down_revision = "0066_objective_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check,
            ADD CONSTRAINT worker_health_capability_check CHECK (capability IN
                ('ranking', 'research', 'knowledge', 'evaluation', 'import', 'reports', 'objective_review', 'objective_model'));
        CREATE TABLE ar.objective_model_calls (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            operation text NOT NULL,
            request_sha256 ar.sha256 NOT NULL,
            route_id text NOT NULL,
            rate_card_id uuid NOT NULL REFERENCES ar.model_rate_cards(id),
            estimated_tokens integer NOT NULL CHECK (estimated_tokens > 0),
            quota_reservations jsonb NOT NULL CHECK (jsonb_typeof(quota_reservations) = 'array'),
            actual_tokens integer CHECK (actual_tokens >= 0),
            charged_micros bigint CHECK (charged_micros >= 0),
            result jsonb CHECK (jsonb_typeof(result) = 'object'),
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            settled_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, plan_id, operation),
            FOREIGN KEY (workspace_id, project_id, plan_id) REFERENCES ar.research_runs(workspace_id, project_id, plan_id),
            CHECK ((actual_tokens IS NULL) = (settled_at IS NULL))
        );
        ALTER TABLE ar.objective_model_calls ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.objective_model_calls FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_objective_model_calls ON ar.objective_model_calls TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.objective_model_calls FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.objective_model_calls TO ar_control;
        GRANT UPDATE (actual_tokens, charged_micros, result, settled_at) ON ar.objective_model_calls TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.objective_model_calls IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.objective_model_calls NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.objective_model_calls) THEN
                RAISE EXCEPTION 'retain objective model admission receipts before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.objective_model_calls;
        ALTER TABLE ar.worker_health NO FORCE ROW LEVEL SECURITY;
        DELETE FROM ar.worker_health WHERE capability = 'objective_model';
        ALTER TABLE ar.worker_health FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check,
            ADD CONSTRAINT worker_health_capability_check CHECK (capability IN
                ('ranking', 'research', 'knowledge', 'evaluation', 'import', 'reports', 'objective_review'))
    """)
