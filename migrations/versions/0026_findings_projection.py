"""Project source-linked findings into their own scoped search index."""

from alembic import op

revision = "0026_findings_projection"
down_revision = "0025_durable_admin"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        GRANT INSERT ON ar.outbox_events TO ar_research;
        GRANT UPDATE (status, attempt_count, published_at) ON ar.outbox_events TO ar_control;
        GRANT INSERT ON ar.research_findings TO ar_control;
        CREATE POLICY control_validation_findings ON ar.research_findings AS RESTRICTIVE FOR INSERT TO ar_control
            WITH CHECK (evaluation_id IS NOT NULL AND status = 'active'
                AND kind IN ('observation', 'negative_result'));
        GRANT UPDATE (vectors) ON ar.embedding_operations TO ar_control;
        CREATE POLICY clear_published_embedding_cache ON ar.embedding_operations AS RESTRICTIVE FOR UPDATE TO ar_control
            USING (settled_tokens IS NOT NULL) WITH CHECK (vectors IS NULL)
    """)


def downgrade():
    op.execute("""
        DROP POLICY clear_published_embedding_cache ON ar.embedding_operations;
        REVOKE UPDATE (vectors) ON ar.embedding_operations FROM ar_control;
        DROP POLICY control_validation_findings ON ar.research_findings;
        REVOKE INSERT ON ar.research_findings FROM ar_control;
        REVOKE UPDATE (status, attempt_count, published_at) ON ar.outbox_events FROM ar_control;
        REVOKE INSERT ON ar.outbox_events FROM ar_research
    """)
