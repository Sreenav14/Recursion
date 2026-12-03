"""Link settled provider operations to scoped durable research results."""

from alembic import op

revision = "0033_research_receipts"
down_revision = "0032_draft_wait_reason"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DO $$
        DECLARE constraint_name name;
        BEGIN
            SELECT conname INTO STRICT constraint_name
            FROM pg_constraint WHERE conrelid = 'ar.provider_quota_operations'::regclass
                AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%settled%'
                AND pg_get_constraintdef(oid) LIKE '%result_artifact_id%';
            EXECUTE format('ALTER TABLE ar.provider_quota_operations DROP CONSTRAINT %I', constraint_name);
        END $$;
        ALTER TABLE ar.provider_quota_operations ADD COLUMN result_key text,
            ADD CONSTRAINT provider_operation_inline_result_fk
                FOREIGN KEY (workspace_id, project_id, campaign_id, result_key)
                REFERENCES ar.research_call_results (workspace_id, project_id, campaign_id, operation_key),
            ADD CONSTRAINT provider_operation_result_present CHECK (
                (result_key IS NULL OR (result_key = logical_operation_key
                    AND result_artifact_id IS NULL AND invalid_result IS NULL))
                AND (status <> 'settled' OR result_artifact_id IS NOT NULL
                    OR invalid_result IS NOT NULL OR result_key IS NOT NULL)
            );
        GRANT UPDATE (result_key) ON ar.provider_quota_operations TO ar_control;
        CREATE POLICY migrator_receipt_downgrade_check ON ar.provider_quota_operations
            FOR SELECT TO recursion_migrator USING (true);
        CREATE TABLE ar.provider_route_suspensions (
            provider_account_alias text NOT NULL,
            route_id text NOT NULL,
            suspended_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (provider_account_alias, route_id)
        );
        GRANT SELECT, INSERT ON ar.provider_route_suspensions TO ar_control
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.provider_quota_operations WHERE result_key IS NOT NULL) THEN
                RAISE EXCEPTION 'Resolve existing operation receipts before downgrade';
            END IF;
            IF EXISTS (SELECT FROM ar.provider_route_suspensions) THEN
                RAISE EXCEPTION 'Resolve existing provider route suspensions before downgrade';
            END IF;
        END $$;
        DROP TABLE ar.provider_route_suspensions;
        DROP POLICY migrator_receipt_downgrade_check ON ar.provider_quota_operations;
        ALTER TABLE ar.provider_quota_operations
            DROP CONSTRAINT provider_operation_result_present,
            DROP COLUMN result_key,
            ADD CHECK (status <> 'settled' OR result_artifact_id IS NOT NULL OR invalid_result IS NOT NULL)
    """)
