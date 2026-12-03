"""Bound benchmark import claims independently of versioned object writes."""

from alembic import op

revision = "0053_import_claims"
down_revision = "0052_staging_cleanup"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.benchmark_imports ADD COLUMN claim_token uuid,
            ADD COLUMN eligible_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            ADD COLUMN attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3);
        GRANT UPDATE (claim_token, eligible_at, attempts) ON ar.benchmark_imports TO ar_benchmark_importer
    """)


def downgrade():
    op.execute("ALTER TABLE ar.benchmark_imports DROP COLUMN claim_token, DROP COLUMN eligible_at, DROP COLUMN attempts")
