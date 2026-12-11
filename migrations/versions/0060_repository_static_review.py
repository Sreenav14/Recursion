"""Allow a scoped, read-only repository review on the research queue."""

from alembic import op

revision = "0060_repository_static_review"
down_revision = "0059_research_plan_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs
            ALTER COLUMN fixture_sha256 DROP NOT NULL,
            ADD COLUMN analysis_sha256 ar.sha256,
            ADD CONSTRAINT research_run_one_source CHECK (
                (fixture_sha256 IS NULL) <> (analysis_sha256 IS NULL)
                AND (analysis_sha256 IS NULL OR NOT confirmation_required)
            );
        GRANT INSERT (analysis_sha256) ON ar.research_runs TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs WHERE analysis_sha256 IS NOT NULL) THEN
                RAISE EXCEPTION 'archive static repository review runs before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_runs DROP CONSTRAINT research_run_one_source,
            DROP COLUMN analysis_sha256, ALTER COLUMN fixture_sha256 SET NOT NULL
    """)
