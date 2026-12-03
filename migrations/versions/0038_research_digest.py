"""Preserve legacy result receipts and version effective transport identity."""

from alembic import op

revision = "0038_research_digest"
down_revision = "0037_query_eligibility"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_call_results DROP CONSTRAINT research_call_results_digest_version_check,
            ADD CONSTRAINT research_call_results_digest_version_check CHECK (digest_version IN (1, 2, 3))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.research_call_results DROP CONSTRAINT research_call_results_digest_version_check,
            ADD CONSTRAINT research_call_results_digest_version_check CHECK (digest_version IN (1, 2))
    """)
