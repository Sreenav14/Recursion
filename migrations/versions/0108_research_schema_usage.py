"""Allow the dedicated NOINHERIT research login to resolve the discovery function."""
from alembic import op

revision = "0108_research_schema_usage"
down_revision = "0107_shared_research_scopes"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        DO $grant$ BEGIN
          IF current_database() = 'recursion_rehearsal_071_087'
             AND to_regrole('recursion_lab_91cce7eb_research') IS NOT NULL THEN
            GRANT USAGE ON SCHEMA ar TO recursion_lab_91cce7eb_research;
          END IF;
        END $grant$;
    """)


def downgrade():
    op.execute("""
        DO $grant$ BEGIN
          IF current_database() = 'recursion_rehearsal_071_087'
             AND to_regrole('recursion_lab_91cce7eb_research') IS NOT NULL THEN
            REVOKE USAGE ON SCHEMA ar FROM recursion_lab_91cce7eb_research;
          END IF;
        END $grant$;
    """)
