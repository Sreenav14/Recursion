"""Scoped workspace, project, source and object metadata for M1."""

from alembic import op

revision = "0001_storage"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE SCHEMA ar;
        REVOKE ALL ON SCHEMA ar FROM PUBLIC;
        CREATE DOMAIN ar.sha256 AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
        CREATE FUNCTION ar.workspace_context() RETURNS uuid LANGUAGE sql STABLE AS $$
            SELECT nullif(current_setting('app.workspace_id', true), '')::uuid
        $$;

        CREATE TABLE ar.workspaces (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL,
            status text NOT NULL CHECK (status IN ('active', 'deleting', 'deleted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE ar.projects (
            workspace_id uuid NOT NULL REFERENCES ar.workspaces (id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL,
            domain text NOT NULL DEFAULT 'rag_retrieval' CHECK (domain = 'rag_retrieval'),
            status text NOT NULL CHECK (status IN ('active', 'archived', 'deleting', 'deleted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id)
        );

        CREATE TABLE ar.artifacts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            kind text NOT NULL,
            bucket text NOT NULL CHECK (bucket IN ('ar-sources', 'ar-artifacts', 'ar-reports')),
            object_key text NOT NULL,
            object_version text NOT NULL CHECK (object_version NOT IN ('', 'null')),
            sha256 ar.sha256 NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
            media_type text NOT NULL,
            status text NOT NULL CHECK (status IN ('pending', 'ready', 'missing', 'deleting', 'deleted')),
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            retention_until timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            UNIQUE (bucket, object_key, object_version)
        );

        CREATE TABLE ar.sources (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL,
            kind text NOT NULL CHECK (kind IN ('document', 'literature', 'technical_note')),
            status text NOT NULL CHECK (status IN ('active', 'archived', 'deleting', 'deleted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)
        );

        CREATE TABLE ar.source_versions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            source_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            raw_artifact_id uuid NOT NULL,
            parsed_artifact_id uuid,
            content_sha256 ar.sha256 NOT NULL,
            parser_version text NOT NULL,
            status text NOT NULL CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            ready_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, source_id) REFERENCES ar.sources (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, raw_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, parsed_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, source_id, revision),
            UNIQUE (workspace_id, project_id, source_id, id),
            CHECK (status <> 'ready' OR (parsed_artifact_id IS NOT NULL AND ready_at IS NOT NULL))
        );

        CREATE FUNCTION ar.protect_columns() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE col text;
        BEGIN
            FOREACH col IN ARRAY TG_ARGV LOOP
                IF (to_jsonb(OLD)->col) IS DISTINCT FROM (to_jsonb(NEW)->col) THEN
                    RAISE EXCEPTION 'immutable column %.%', TG_TABLE_NAME, col;
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER artifact_identity BEFORE UPDATE ON ar.artifacts FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'kind', 'bucket', 'object_key',
            'object_version', 'sha256', 'size_bytes', 'media_type'
        );
        CREATE TRIGGER source_identity BEFORE UPDATE ON ar.source_versions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'source_id', 'revision', 'raw_artifact_id',
            'content_sha256', 'parser_version'
        );
        CREATE TRIGGER ready_source_identity BEFORE UPDATE ON ar.source_versions FOR EACH ROW
        WHEN (OLD.status = 'ready') EXECUTE FUNCTION ar.protect_columns('status', 'parsed_artifact_id', 'ready_at');

        GRANT USAGE ON SCHEMA ar TO ar_control, ar_ingestion;
        GRANT SELECT ON ar.workspaces, ar.projects, ar.artifacts, ar.sources, ar.source_versions TO ar_control;
        GRANT INSERT ON ar.workspaces, ar.projects TO ar_control;
        GRANT UPDATE (name, status, updated_at) ON ar.workspaces, ar.projects TO ar_control;
        GRANT SELECT ON ar.projects, ar.artifacts, ar.sources, ar.source_versions TO ar_ingestion;
        GRANT INSERT ON ar.artifacts, ar.sources, ar.source_versions TO ar_ingestion;
        GRANT UPDATE (status, retention_until) ON ar.artifacts TO ar_ingestion;
        GRANT UPDATE (name, status, updated_at) ON ar.sources TO ar_ingestion;
        GRANT UPDATE (status, parsed_artifact_id, ready_at) ON ar.source_versions TO ar_ingestion
    """)
    for table in ("workspaces", "projects", "artifacts", "sources", "source_versions"):
        scope = "id" if table == "workspaces" else "workspace_id"
        op.execute(f"ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON ar.{table} "
                   f"USING ({scope} = ar.workspace_context()) WITH CHECK ({scope} = ar.workspace_context())")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.source_versions, ar.sources, ar.artifacts, ar.projects, ar.workspaces;
        DROP FUNCTION ar.protect_columns(), ar.workspace_context();
        DROP DOMAIN ar.sha256;
        DROP SCHEMA ar
    """)
