"""Allow the identity role to discover the current user's workspaces."""

from alembic import op

revision = "0015_workspace_discovery"
down_revision = "0014_holdout_dispatch"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE POLICY identity_workspace_lookup ON ar.workspaces FOR SELECT TO ar_identity
        USING (EXISTS (
            SELECT FROM ar.memberships m
            WHERE m.workspace_id = workspaces.id
                AND m.user_id = nullif(current_setting('app.user_id', true), '')::uuid
        ))
    """)


def downgrade():
    op.execute("DROP POLICY identity_workspace_lookup ON ar.workspaces")
