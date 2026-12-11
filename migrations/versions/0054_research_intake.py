"""Add immutable repository snapshots and objective-first plan proposals."""

from alembic import op

revision = "0054_research_intake"
down_revision = "0053_import_claims"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.repository_snapshots (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL,
            created_by uuid NOT NULL REFERENCES ar.users(id),
            archive_sha256 ar.sha256 NOT NULL,
            archive_size integer NOT NULL CHECK (archive_size BETWEEN 1 AND 10485760),
            object_key text NOT NULL,
            object_version text NOT NULL CHECK (btrim(object_version) NOT IN ('', 'null')),
            manifest_sha256 ar.sha256 NOT NULL,
            analysis jsonb NOT NULL CHECK (jsonb_typeof(analysis) = 'object'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, archive_sha256),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects(workspace_id, id),
            CHECK (object_key = workspace_id::text || '/' || project_id::text || '/repository/' || archive_sha256::text)
        );
        CREATE TABLE ar.research_intakes (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL,
            created_by uuid NOT NULL REFERENCES ar.users(id),
            request_sha256 ar.sha256 NOT NULL,
            snapshot_id uuid,
            plan_sha256 ar.sha256 NOT NULL,
            plan jsonb NOT NULL CHECK (jsonb_typeof(plan) = 'object'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects(workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, snapshot_id)
                REFERENCES ar.repository_snapshots(workspace_id, project_id, id)
        );
        CREATE INDEX research_intake_history
            ON ar.research_intakes (workspace_id, project_id, created_at DESC, id DESC);
    """)
    for table in ("repository_snapshots", "research_intakes"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY project_workspace ON ar.{table} TO ar_control
                USING (workspace_id = ar.workspace_context())
                WITH CHECK (workspace_id = ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
            GRANT SELECT, INSERT ON ar.{table} TO ar_control;
        """)


def downgrade():
    op.execute("DROP TABLE ar.research_intakes, ar.repository_snapshots")
