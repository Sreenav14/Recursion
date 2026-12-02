"""Persist the browser's public evidence registry without exposing private rankings."""

from alembic import op

revision = "0027_public_artifacts"
down_revision = "0026_findings_projection"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER POLICY control_report_artifact_insert ON ar.artifacts
            WITH CHECK (status = 'ready' AND (
                (bucket = 'ar-reports' AND kind IN ('report', 'report_manifest')) OR
                (bucket = 'ar-sources' AND kind IN ('source_text', 'corpus_manifest')) OR
                (bucket = 'ar-artifacts' AND kind = 'manual_evidence')
            ));
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus', 'protocol', 'dataset_import', 'artifact'))
    """)


def downgrade():
    op.execute("""
        ALTER POLICY control_report_artifact_insert ON ar.artifacts
            WITH CHECK (status = 'ready' AND (
                (bucket = 'ar-reports' AND kind IN ('report', 'report_manifest')) OR
                (bucket = 'ar-sources' AND kind IN ('source_text', 'corpus_manifest'))
            ));
        ALTER TABLE ar.content_requests NO FORCE ROW LEVEL SECURITY;
        DELETE FROM ar.content_requests WHERE operation = 'artifact';
        ALTER TABLE ar.content_requests FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus', 'protocol', 'dataset_import')) NOT VALID
    """)
