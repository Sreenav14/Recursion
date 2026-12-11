"""Let the existing confirmation function owner see its scoped research rows."""

from alembic import op

revision = "0071_confirmation_scope"
down_revision = "0070_sandbox_fixture_security"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE POLICY repository_confirmation_owner_read ON ar.research_intakes
            FOR SELECT TO CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY repository_confirmation_owner_read ON ar.research_runs
            FOR SELECT TO CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY repository_confirmation_owner_update ON ar.research_runs
            FOR UPDATE TO CURRENT_USER USING (workspace_id = ar.workspace_context())
            WITH CHECK (workspace_id = ar.workspace_context());
    """)


def downgrade():
    op.execute("""
        DROP POLICY repository_confirmation_owner_update ON ar.research_runs;
        DROP POLICY repository_confirmation_owner_read ON ar.research_runs;
        DROP POLICY repository_confirmation_owner_read ON ar.research_intakes;
    """)
