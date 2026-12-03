"""Freeze in-flight durable draft round inputs for deterministic replay."""

from alembic import op

revision = "0042_draft_round_input"
down_revision = "0041_confirmation_eligibility"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.draft_research ADD COLUMN active_round_input_sha256 text
            CHECK (active_round_input_sha256 ~ '^[0-9a-f]{64}$');
        GRANT UPDATE (active_round_input_sha256) ON ar.draft_research TO ar_control
    """)


def downgrade():
    op.execute("ALTER TABLE ar.draft_research DROP COLUMN active_round_input_sha256")
