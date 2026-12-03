"""Allow narrowly scoped finding projection leases."""

from alembic import op

revision = "0030_outbox_leases"
down_revision = "0029_research_retry"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        GRANT UPDATE (lease_owner, lease_until, fencing_token, run_after) ON ar.outbox_events TO ar_control;
        CREATE INDEX finding_outbox_lease_expiration ON ar.outbox_events (workspace_id, project_id, lease_until, id)
            WHERE event_type = 'finding.recorded' AND status = 'publishing'
    """)


def downgrade():
    op.execute("""
        DROP INDEX ar.finding_outbox_lease_expiration;
        REVOKE UPDATE (lease_owner, lease_until, fencing_token, run_after) ON ar.outbox_events FROM ar_control
    """)
