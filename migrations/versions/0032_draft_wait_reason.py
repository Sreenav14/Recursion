"""Store retryable draft waits separately from terminal stop reasons."""

from alembic import op

revision = "0032_draft_wait_reason"
down_revision = "0031_validation_claims"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.draft_research ADD COLUMN wait_reason text
            CHECK (wait_reason IN ('quota_exhausted', 'quota_unconfigured'));
        GRANT UPDATE (wait_reason) ON ar.draft_research TO ar_control
    """)


def downgrade():
    op.execute("ALTER TABLE ar.draft_research DROP COLUMN wait_reason")
