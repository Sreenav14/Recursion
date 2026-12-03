"""Track staging intent before writing versioned objects and ephemeral indexes."""

from alembic import op

revision = "0050_staged_assets"
down_revision = "0049_worker_health"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.staged_assets (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            bucket text NOT NULL CHECK (bucket IN ('ar-artifacts', 'ar-reports', 'ar-holdout-queries',
                'ar-final-evidence', 'ar-benchmarks', 'opensearch')),
            object_key text NOT NULL,
            object_version text,
            expires_at timestamptz NOT NULL,
            state text NOT NULL CHECK (state IN ('staging', 'registered', 'removed')),
            PRIMARY KEY (workspace_id, project_id, bucket, object_key),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            CHECK (object_version IS NULL OR btrim(object_version) NOT IN ('', 'null'))
        );
        CREATE INDEX staged_assets_expired ON ar.staged_assets (workspace_id, project_id, expires_at)
            WHERE state = 'staging';
        ALTER TABLE ar.staged_assets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.staged_assets FORCE ROW LEVEL SECURITY;
        CREATE POLICY staging_scope ON ar.staged_assets TO ar_control, ar_evaluator
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY control_buckets ON ar.staged_assets AS RESTRICTIVE TO ar_control
            USING (bucket IN ('ar-artifacts', 'ar-reports', 'opensearch'))
            WITH CHECK (bucket IN ('ar-artifacts', 'ar-reports', 'opensearch'));
        CREATE POLICY evaluator_buckets ON ar.staged_assets AS RESTRICTIVE TO ar_evaluator
            USING (bucket IN ('ar-holdout-queries', 'ar-final-evidence', 'opensearch'))
            WITH CHECK (bucket IN ('ar-holdout-queries', 'ar-final-evidence', 'opensearch'));
        CREATE POLICY importer_staging ON ar.staged_assets TO ar_benchmark_importer
            USING (workspace_id = ar.workspace_context() AND bucket = 'ar-benchmarks')
            WITH CHECK (workspace_id = ar.workspace_context() AND bucket = 'ar-benchmarks');
        GRANT SELECT, INSERT ON ar.staged_assets TO ar_control, ar_evaluator, ar_benchmark_importer;
        GRANT UPDATE (object_version, expires_at, state) ON ar.staged_assets TO ar_control, ar_evaluator, ar_benchmark_importer
    """)


def downgrade():
    op.execute("DROP TABLE ar.staged_assets")
