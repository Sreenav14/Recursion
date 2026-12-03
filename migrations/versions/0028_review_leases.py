"""Allow development review I/O outside of the claim transaction."""

from alembic import op

revision = "0028_review_leases"
down_revision = "0027_public_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.development_reviews
            ADD COLUMN claim_token uuid,
            ADD COLUMN lease_until timestamptz,
            ADD COLUMN attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 3),
            ADD CHECK ((claim_token IS NULL) = (lease_until IS NULL));
        GRANT UPDATE (claim_token, lease_until, attempt_count) ON ar.development_reviews TO ar_evaluator
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.development_reviews
            DROP COLUMN claim_token,
            DROP COLUMN lease_until,
            DROP COLUMN attempt_count
    """)
