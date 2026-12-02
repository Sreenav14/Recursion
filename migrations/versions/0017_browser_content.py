"""Persist browser source revisions, frozen corpora and write replays."""

from alembic import op

revision = "0017_browser_content"
down_revision = "0016_knowledge_projection"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER POLICY control_report_artifact_insert ON ar.artifacts
            WITH CHECK (status = 'ready' AND (
                (bucket = 'ar-reports' AND kind IN ('report', 'report_manifest')) OR
                (bucket = 'ar-sources' AND kind IN ('source_text', 'corpus_manifest'))
            ));
        GRANT INSERT ON ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents TO ar_control;
        GRANT UPDATE (status, frozen_at) ON ar.corpus_versions TO ar_control;
        CREATE POLICY control_corpus_freeze ON ar.corpus_versions AS RESTRICTIVE FOR UPDATE TO ar_control
            USING (status = 'draft') WITH CHECK (status IN ('draft', 'frozen'));

        CREATE TABLE ar.content_requests (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            actor_id uuid NOT NULL,
            operation text NOT NULL CHECK (operation IN ('upload', 'revision', 'corpus')),
            request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 128),
            request_sha256 ar.sha256 NOT NULL,
            result_id uuid NOT NULL,
            PRIMARY KEY (workspace_id, project_id, actor_id, operation, request_key),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (actor_id) REFERENCES ar.users (id)
        );
        ALTER TABLE ar.content_requests ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.content_requests FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.content_requests TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.content_requests TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP TABLE ar.content_requests;
        DROP POLICY control_corpus_freeze ON ar.corpus_versions;
        REVOKE UPDATE (status, frozen_at) ON ar.corpus_versions FROM ar_control;
        REVOKE INSERT ON ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents FROM ar_control;
        ALTER POLICY control_report_artifact_insert ON ar.artifacts
            WITH CHECK (bucket = 'ar-reports' AND kind IN ('report', 'report_manifest') AND status = 'ready')
    """)
