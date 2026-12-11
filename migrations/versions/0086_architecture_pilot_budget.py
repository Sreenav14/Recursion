"""Transactional shared budget for the opt-in four-arm benchmark pilot."""

from alembic import op

revision = "0086_architecture_pilot_budget"
down_revision = "0085_objective_agent_grants"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.architecture_pilots (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL,
            protocol_sha256 ar.sha256 NOT NULL,
            protocol jsonb NOT NULL CHECK (jsonb_typeof(protocol) = 'object' AND octet_length(protocol::text) <= 65536),
            started_at timestamptz NOT NULL,
            deadline timestamptz NOT NULL CHECK (deadline > started_at AND deadline <= started_at+interval '8 hours'),
            paused_reason text CHECK (paused_reason IN ('operator_pause','provider_usage_uncertain',
                'provider_overage','guest_teardown_unverified','operation_lease_expired')),
            PRIMARY KEY (workspace_id,project_id,id),
            FOREIGN KEY (workspace_id,project_id) REFERENCES ar.projects(workspace_id,id)
        );
        CREATE TABLE ar.architecture_pilot_runs (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            pilot_id uuid NOT NULL,
            task_id text NOT NULL CHECK (task_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}$'),
            arm text NOT NULL CHECK (arm IN ('A','B','C','D')),
            started_at timestamptz,
            deadline timestamptz,
            closed_at timestamptz,
            PRIMARY KEY (workspace_id,project_id,pilot_id,task_id,arm),
            FOREIGN KEY (workspace_id,project_id,pilot_id) REFERENCES ar.architecture_pilots(workspace_id,project_id,id),
            CHECK ((started_at IS NULL AND deadline IS NULL AND closed_at IS NULL) OR (
                started_at IS NOT NULL AND deadline IS NOT NULL AND deadline > started_at
                AND deadline <= started_at+interval '15 minutes' AND (closed_at IS NULL OR closed_at >= started_at)
            ))
        );
        CREATE TABLE ar.architecture_pilot_operations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            pilot_id uuid NOT NULL,
            task_id text NOT NULL,
            arm text NOT NULL,
            operation text NOT NULL CHECK (operation ~ '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}$'),
            signature ar.sha256 NOT NULL,
            kind text NOT NULL CHECK (kind IN ('provider','tool','experiment')),
            reasoning_id text CHECK (reasoning_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}$'),
            claim_token uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            state text NOT NULL CHECK (state IN ('pending','settled','uncertain')),
            reserved_tokens integer NOT NULL CHECK (reserved_tokens BETWEEN 0 AND 24000),
            reserved_micros bigint NOT NULL CHECK (reserved_micros BETWEEN 0 AND 250000),
            held_storage_bytes bigint NOT NULL CHECK (held_storage_bytes BETWEEN 0 AND 2162688),
            actual_tokens bigint CHECK (actual_tokens BETWEEN 0 AND 9007199254740991),
            actual_micros bigint CHECK (actual_micros BETWEEN 0 AND 9007199254740991),
            finished_at timestamptz,
            PRIMARY KEY (workspace_id,project_id,pilot_id,operation),
            FOREIGN KEY (workspace_id,project_id,pilot_id,task_id,arm)
                REFERENCES ar.architecture_pilot_runs(workspace_id,project_id,pilot_id,task_id,arm),
            CHECK ((kind='provider' AND reasoning_id IS NOT NULL AND reserved_tokens > 0 AND held_storage_bytes=0)
                OR (kind<>'provider' AND reasoning_id IS NULL AND reserved_tokens=0 AND reserved_micros=0)),
            CHECK (held_storage_bytes=0 OR kind='experiment'),
            CHECK ((state='pending') = (finished_at IS NULL)),
            CHECK ((actual_tokens IS NULL) = (actual_micros IS NULL)),
            CHECK ((actual_tokens IS NOT NULL) = (kind='provider' AND state='settled'))
        );
    """)
    for table in ("architecture_pilots", "architecture_pilot_runs", "architecture_pilot_operations"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY scoped ON ar.{table} TO ar_control
                USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
            GRANT SELECT, INSERT ON ar.{table} TO ar_control;
        """)
    op.execute("""
        GRANT UPDATE(paused_reason) ON ar.architecture_pilots TO ar_control;
        GRANT UPDATE(started_at,deadline,closed_at) ON ar.architecture_pilot_runs TO ar_control;
        GRANT UPDATE(state,actual_tokens,actual_micros,finished_at) ON ar.architecture_pilot_operations TO ar_control;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.architecture_pilots IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.architecture_pilots DISABLE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.architecture_pilots) THEN
                RAISE EXCEPTION 'retain architecture pilot evidence before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.architecture_pilot_operations;
        DROP TABLE ar.architecture_pilot_runs;
        DROP TABLE ar.architecture_pilots;
    """)

