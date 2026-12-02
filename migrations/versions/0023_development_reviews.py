"""Persist evaluator-owned reviews of frozen development inputs."""

from alembic import op

revision = "0023_development_reviews"
down_revision = "0022_embedding_usage"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.development_reviews (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            revision bigint NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'ready', 'failed')),
            result jsonb CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, revision),
            FOREIGN KEY (workspace_id, project_id, campaign_id)
                REFERENCES ar.campaigns (workspace_id, project_id, id),
            CHECK ((status = 'ready') = (result IS NOT NULL))
        );
        CREATE INDEX queued_development_reviews ON ar.development_reviews (workspace_id, project_id, created_at, id)
            WHERE status = 'queued';
        ALTER TABLE ar.development_reviews ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.development_reviews FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.development_reviews TO ar_control, ar_evaluator
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT ON ar.development_reviews TO ar_control, ar_evaluator;
        GRANT INSERT (workspace_id, project_id, campaign_id, revision, status) ON ar.development_reviews TO ar_control;
        GRANT UPDATE (status, result) ON ar.development_reviews TO ar_evaluator;
        GRANT SELECT (workspace_id, project_id, id, name, status) ON ar.sources TO ar_evaluator;
        GRANT SELECT (workspace_id, project_id, id, parsed_artifact_id, status) ON ar.source_versions TO ar_evaluator
    """)


def downgrade():
    op.execute("""
        REVOKE SELECT (workspace_id, project_id, id, parsed_artifact_id, status) ON ar.source_versions FROM ar_evaluator;
        REVOKE SELECT (workspace_id, project_id, id, name, status) ON ar.sources FROM ar_evaluator;
        DROP TABLE ar.development_reviews
    """)
