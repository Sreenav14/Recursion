"""Enable persistent membership revisions and budget approval decisions."""

from alembic import op

revision = "0025_durable_admin"
down_revision = "0024_research_rounds"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.memberships ADD COLUMN id uuid NOT NULL DEFAULT gen_random_uuid(),
            ADD COLUMN revision uuid NOT NULL DEFAULT gen_random_uuid(),
            ADD UNIQUE (workspace_id, id);
        GRANT DELETE ON ar.memberships TO ar_control;
        GRANT UPDATE (budget_limit_micros) ON ar.campaigns TO ar_control;
        ALTER TABLE ar.approvals ADD COLUMN decision_reason text
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.approvals DROP COLUMN decision_reason;
        REVOKE UPDATE (budget_limit_micros) ON ar.campaigns FROM ar_control;
        REVOKE DELETE ON ar.memberships FROM ar_control;
        ALTER TABLE ar.memberships DROP COLUMN revision, DROP COLUMN id
    """)
