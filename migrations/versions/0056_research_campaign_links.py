"""Link each approved retrieval setup to its scoped campaign."""

from alembic import op

revision = "0056_research_campaign_links"
down_revision = "0055_research_fixture_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.research_campaign_links (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            PRIMARY KEY (workspace_id, project_id, plan_id),
            UNIQUE (workspace_id, project_id, campaign_id),
            FOREIGN KEY (workspace_id, project_id, plan_id)
                REFERENCES ar.research_intakes(workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id)
                REFERENCES ar.campaigns(workspace_id, project_id, id)
        );
        ALTER TABLE ar.research_campaign_links ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_campaign_links FORCE ROW LEVEL SECURITY;
        CREATE POLICY research_link_scope ON ar.research_campaign_links TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.research_campaign_links FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.research_campaign_links TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_campaign_links IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_campaign_links NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_campaign_links) THEN
                RAISE EXCEPTION 'archive research campaign links before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.research_campaign_links
    """)
