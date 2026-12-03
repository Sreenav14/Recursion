"""Version draft research controls and store their existing command receipts."""

from alembic import op

revision = "0043_draft_control_receipts"
down_revision = "0042_draft_round_input"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.draft_research ADD COLUMN control_version bigint NOT NULL DEFAULT 1 CHECK (control_version > 0);
        GRANT UPDATE (control_version) ON ar.draft_research TO ar_control;
        ALTER TABLE ar.campaign_control_requests DROP CONSTRAINT campaign_control_requests_command_check,
            ADD CONSTRAINT campaign_control_requests_command_check
            CHECK (command IN ('start', 'pause', 'resume', 'cancel', 'budget_decision', 'research_pause', 'research_resume'))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.campaign_control_requests DROP CONSTRAINT campaign_control_requests_command_check,
            ADD CONSTRAINT campaign_control_requests_command_check
            CHECK (command IN ('start', 'pause', 'resume', 'cancel', 'budget_decision'));
        ALTER TABLE ar.draft_research DROP COLUMN control_version
    """)
