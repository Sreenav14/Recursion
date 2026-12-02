"""Stage browser benchmark uploads for the isolated importer."""

from alembic import op

revision = "0019_benchmark_imports"
down_revision = "0018_protocol_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus', 'protocol', 'dataset_import'));

        CREATE TABLE ar.benchmark_imports (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL,
            corpus_id uuid NOT NULL,
            dataset_id uuid NOT NULL,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            content bytea,
            status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'ready', 'failed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, corpus_id)
                REFERENCES ar.corpus_versions (workspace_id, project_id, id),
            CHECK ((status = 'queued' AND content IS NOT NULL AND octet_length(content) BETWEEN 1 AND 2097152)
                OR (status IN ('ready', 'failed') AND content IS NULL))
        );
        CREATE INDEX benchmark_imports_pending ON ar.benchmark_imports (workspace_id, project_id, created_at, id)
            WHERE status = 'queued';
        CREATE INDEX benchmark_imports_recent ON ar.benchmark_imports
            (workspace_id, project_id, (status = 'queued') DESC, created_at DESC, id DESC);
        ALTER TABLE ar.benchmark_imports ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.benchmark_imports FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.benchmark_imports TO ar_control, ar_benchmark_importer
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT INSERT (workspace_id, project_id, id, corpus_id, dataset_id, name, content)
            ON ar.benchmark_imports TO ar_control;
        GRANT SELECT (workspace_id, project_id, id, dataset_id, name, status, created_at)
            ON ar.benchmark_imports TO ar_control;
        GRANT SELECT ON ar.benchmark_imports TO ar_benchmark_importer;
        GRANT UPDATE (status, content) ON ar.benchmark_imports TO ar_benchmark_importer;
        GRANT SELECT (workspace_id, id, status) ON ar.projects TO ar_benchmark_importer
    """)


def downgrade():
    op.execute("""
        REVOKE SELECT (workspace_id, id, status) ON ar.projects FROM ar_benchmark_importer;
        DROP TABLE ar.benchmark_imports;
        ALTER TABLE ar.content_requests NO FORCE ROW LEVEL SECURITY;
        DELETE FROM ar.content_requests WHERE operation = 'dataset_import';
        ALTER TABLE ar.content_requests FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus', 'protocol')) NOT VALID
    """)
