"""Persist scoped worker capability observations."""

from alembic import op

revision = "0049_worker_health"
down_revision = "0048_report_runtime"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.worker_health (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            capability text NOT NULL CHECK (capability IN ('ranking', 'research', 'knowledge', 'evaluation',
                'import', 'reports')),
            state text NOT NULL CHECK (state IN ('ready', 'busy', 'degraded')),
            checked_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            last_ready_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, capability),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            CHECK (expires_at > checked_at)
        );
        ALTER TABLE ar.worker_health ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.worker_health FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_health ON ar.worker_health
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY evaluator_health ON ar.worker_health AS RESTRICTIVE TO ar_evaluator
            USING (capability = 'evaluation') WITH CHECK (capability = 'evaluation');
        CREATE POLICY importer_health ON ar.worker_health AS RESTRICTIVE TO ar_benchmark_importer
            USING (capability = 'import') WITH CHECK (capability = 'import');
        GRANT SELECT, INSERT ON ar.worker_health TO ar_control, ar_evaluator, ar_benchmark_importer;
        GRANT UPDATE (state, checked_at, expires_at, last_ready_at) ON ar.worker_health
            TO ar_control, ar_evaluator, ar_benchmark_importer
    """)


def downgrade():
    op.execute("DROP TABLE ar.worker_health")
