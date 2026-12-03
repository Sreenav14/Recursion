"""Version durable model request receipts and schedule known quota waits."""

from alembic import op

revision = "0029_research_retry"
down_revision = "0028_review_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_call_results ADD COLUMN digest_version smallint NOT NULL DEFAULT 1
            CHECK (digest_version IN (1, 2));
        ALTER TABLE ar.draft_research ADD COLUMN next_eligible_at timestamptz;
        GRANT UPDATE (next_eligible_at) ON ar.draft_research TO ar_control
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.research_call_results WHERE digest_version = 2) THEN
                RAISE EXCEPTION 'Cannot remove request digest version while version 2 receipts exist';
            END IF;
        END $$;
        ALTER TABLE ar.research_call_results DROP COLUMN digest_version;
        ALTER TABLE ar.draft_research DROP COLUMN next_eligible_at
    """)
