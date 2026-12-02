"""Allow the control role to publish ready semantic knowledge builds."""

from alembic import op

revision = "0016_knowledge_projection"
down_revision = "0015_workspace_discovery"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        GRANT INSERT ON ar.search_builds TO ar_control;
        CREATE POLICY control_knowledge_publish ON ar.search_builds
            AS RESTRICTIVE FOR INSERT TO ar_control
            WITH CHECK (purpose = 'knowledge' AND status = 'ready' AND corpus_version_id IS NOT NULL
                        AND embedding_dimension = 1536 AND document_count > 0 AND ready_at IS NOT NULL)
    """)


def downgrade():
    op.execute("""
        DROP POLICY control_knowledge_publish ON ar.search_builds;
        REVOKE INSERT ON ar.search_builds FROM ar_control
    """)
