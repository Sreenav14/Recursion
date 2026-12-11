"""Separate durable cost reservation, accounted cost and reported charges."""

from alembic import op

revision = "0068_objective_model_budget"
down_revision = "0067_objective_model_calls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.objective_model_calls
            ALTER COLUMN rate_card_id DROP NOT NULL,
            ADD COLUMN reserved_micros bigint NOT NULL DEFAULT 0 CHECK (reserved_micros >= 0),
            ADD COLUMN accounted_micros bigint CHECK (accounted_micros >= 0),
            ADD COLUMN estimated_cost_micros bigint CHECK (estimated_cost_micros >= 0),
            ADD COLUMN usage_source text CHECK (usage_source IN ('provider', 'reserved', 'declined')),
            ADD CONSTRAINT objective_model_rate_binding CHECK (rate_card_id IS NOT NULL OR route_id LIKE 'local-dev:%'),
            ADD CONSTRAINT objective_model_cost_binding CHECK (accounted_micros IS NULL OR usage_source IS NOT NULL);
        GRANT UPDATE (accounted_micros, estimated_cost_micros, usage_source) ON ar.objective_model_calls TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.objective_model_calls IN SHARE ROW EXCLUSIVE MODE;
        ALTER TABLE ar.objective_model_calls NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.objective_model_calls WHERE rate_card_id IS NULL OR reserved_micros > 0 OR usage_source IS NOT NULL) THEN
                RAISE EXCEPTION 'retain objective model budget receipts before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.objective_model_calls FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.objective_model_calls DROP COLUMN reserved_micros,
            DROP COLUMN accounted_micros, DROP COLUMN estimated_cost_micros, DROP COLUMN usage_source,
            DROP CONSTRAINT objective_model_rate_binding, ALTER COLUMN rate_card_id SET NOT NULL
    """)
