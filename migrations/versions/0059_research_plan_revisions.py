"""Keep immutable research plan revisions in the existing scoped catalog."""

from alembic import op

revision = "0059_research_plan_revisions"
down_revision = "0058_repository_confirmation"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_intakes
            ADD COLUMN supersedes_plan_id uuid,
            ADD CONSTRAINT research_intake_predecessor_fk FOREIGN KEY (workspace_id, project_id, supersedes_plan_id)
                REFERENCES ar.research_intakes(workspace_id, project_id, id),
            ADD CONSTRAINT research_intake_one_successor UNIQUE (workspace_id, project_id, supersedes_plan_id),
            ADD CONSTRAINT research_intake_predecessor_matches CHECK (
                supersedes_plan_id IS DISTINCT FROM id AND
                supersedes_plan_id IS NOT DISTINCT FROM (plan->>'supersedes_plan_id')::uuid
            )
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_intakes IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_intakes NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_intakes WHERE supersedes_plan_id IS NOT NULL) THEN
                RAISE EXCEPTION 'archive research plan revisions before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_intakes FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_intakes DROP COLUMN supersedes_plan_id
    """)
