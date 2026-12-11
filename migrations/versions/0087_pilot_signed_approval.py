"""Consume each signed pilot approval once and reserve full paired storage."""

from alembic import op

revision = "0087_pilot_signed_approval"
down_revision = "0086_architecture_pilot_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.architecture_pilots ADD COLUMN signed_plan_sha256 ar.sha256;
        ALTER TABLE ar.architecture_pilots NO FORCE ROW LEVEL SECURITY;
        UPDATE ar.architecture_pilots SET signed_plan_sha256=protocol->>'signed_plan_sha256';
        ALTER TABLE ar.architecture_pilots
            ALTER COLUMN signed_plan_sha256 SET NOT NULL,
            ADD CONSTRAINT architecture_pilots_signed_plan_sha256_key UNIQUE(signed_plan_sha256),
            ADD CONSTRAINT architecture_pilot_signed_plan_pin CHECK (
                (protocol->>'signed_plan_sha256') IS NOT DISTINCT FROM signed_plan_sha256::text);
        ALTER TABLE ar.architecture_pilots FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.architecture_pilot_operations
            DROP CONSTRAINT architecture_pilot_operations_held_storage_bytes_check,
            ADD CONSTRAINT architecture_pilot_operations_held_storage_bytes_check
                CHECK (held_storage_bytes BETWEEN 0 AND 4325376);
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.architecture_pilot_operations
            DROP CONSTRAINT architecture_pilot_operations_held_storage_bytes_check,
            ADD CONSTRAINT architecture_pilot_operations_held_storage_bytes_check
                CHECK (held_storage_bytes BETWEEN 0 AND 2162688);
        ALTER TABLE ar.architecture_pilots DROP COLUMN signed_plan_sha256;
    """)

