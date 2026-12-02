"""Add the M3 model-gateway schema, the M6 identity tables and zero-dollar budget rows.

Handbook ch.09 SS3.1 (CR-06, adopted verbatim): the 0007 budget checks forbid
amount = 0 reservations and zero-delta ledger rows, so a verified free call
cannot be recorded. budget_reservations gains charge_class; amount = 0 is
admitted only for verified_zero (a metered estimate below one microdollar
reserves one micro - amounts are integer micros, so metered stays > 0).
usage_ledger gains actual_charge_status, and a deferred constraint trigger
checks the joined reservation's charge_class before a zero-delta
reserve/release row may commit (a row-local CHECK cannot see the joined
provenance, as SS3.1 directs).

Handbook ch.09 SS3.2 / ch.05: model_rate_cards (global, operator-owned,
immutable), provider_quota_windows (shared, per-dimension), and
provider_quota_operations with normalized per-dimension reservation rows in
provider_quota_operation_dimensions. campaigns gains final_earmark_micros
and the quota-wait columns (wait_reason / next_eligible_at / wait_started_at);
quota waiting stays a running campaign with a wait_reason, never a state.

Identity (data architecture M3/M6 dictionary; handbook ch.02 crosswalk,
ch.03): the seven baseline tables migrations 0001-0007 never built -
ar.users, ar.sessions, ar.memberships, ar.task_dependencies, ar.hypotheses,
ar.approvals, ar.audit_events - with the deferred foreign keys their arrival
unlocks (campaigns.created_by -> users, research_findings.hypothesis_id ->
hypotheses, the FK 0006 explicitly postponed). ar.api_idempotency and
ar.auth_login_transactions stay proposals for the M6 slice, not this revision.
"""

from alembic import op

revision = "0008_gateway_identity"
down_revision = "0007_campaign_execution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Handbook ch.09 SS3.1: zero-dollar budget representation -------------
    op.execute("""
        ALTER TABLE ar.budget_reservations
            ADD COLUMN charge_class text NOT NULL DEFAULT 'metered'
                CHECK (charge_class IN ('verified_zero', 'metered'));
        ALTER TABLE ar.budget_reservations
            DROP CONSTRAINT IF EXISTS budget_reservations_reserved_amount_micros_check,
            DROP CONSTRAINT IF EXISTS budget_reservations_check;
        ALTER TABLE ar.budget_reservations ADD CONSTRAINT budget_reservations_charge_amount CHECK (
            (charge_class = 'verified_zero' AND reserved_amount_micros = 0)
            OR (charge_class = 'metered' AND reserved_amount_micros > 0)
        );
        ALTER TABLE ar.budget_reservations ADD CONSTRAINT budget_reservations_zero_provenance CHECK (
            charge_class <> 'verified_zero' OR btrim(rate_card_version) <> ''
        );
        DROP TRIGGER reservation_identity ON ar.budget_reservations;
        CREATE TRIGGER reservation_identity BEFORE UPDATE ON ar.budget_reservations FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'operation_key', 'category',
            'reserved_amount_micros', 'rate_card_version', 'usage_estimate', 'created_at', 'charge_class'
        );

        ALTER TABLE ar.usage_ledger
            ADD COLUMN actual_charge_status text NOT NULL DEFAULT 'estimated'
                CHECK (actual_charge_status IN ('confirmed_zero', 'estimated', 'confirmed_billed', 'uncertain'));
        ALTER TABLE ar.usage_ledger DROP CONSTRAINT usage_ledger_check;
        ALTER TABLE ar.usage_ledger ADD CONSTRAINT usage_ledger_entry_signs CHECK (
            (entry_type = 'reserve' AND reserved_delta_micros >= 0 AND spent_delta_micros = 0)
            OR (entry_type = 'settle' AND reserved_delta_micros <= 0 AND spent_delta_micros >= 0)
            OR (entry_type = 'release' AND reserved_delta_micros <= 0 AND spent_delta_micros = 0)
            OR (entry_type = 'adjust' AND reserved_delta_micros = 0 AND spent_delta_micros <> 0)
        );

        CREATE FUNCTION ar.check_usage_ledger_charge_class() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE reservation_charge_class text;
        BEGIN
            SELECT reservation.charge_class INTO reservation_charge_class
            FROM ar.budget_reservations AS reservation
            WHERE (reservation.workspace_id, reservation.project_id, reservation.campaign_id, reservation.id)
                = (NEW.workspace_id, NEW.project_id, NEW.campaign_id, NEW.reservation_id);
            IF reservation_charge_class IS NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23503',
                    MESSAGE = 'usage ledger entry references a missing budget reservation';
            END IF;
            IF NEW.entry_type IN ('reserve', 'release') AND NEW.reserved_delta_micros = 0
               AND reservation_charge_class <> 'verified_zero' THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'zero-delta reserve/release entries require a verified_zero reservation';
            END IF;
            IF reservation_charge_class = 'verified_zero' AND NEW.entry_type = 'settle'
               AND NEW.spent_delta_micros > 0 AND NEW.actual_charge_status = 'confirmed_zero' THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'a settle that records a charge cannot be marked confirmed_zero';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE CONSTRAINT TRIGGER usage_ledger_zero_delta_provenance
            AFTER INSERT ON ar.usage_ledger DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION ar.check_usage_ledger_charge_class();

        ALTER TABLE ar.campaigns ADD COLUMN final_earmark_micros ar.usd_micros NOT NULL DEFAULT 0;
        ALTER TABLE ar.campaigns ADD COLUMN wait_reason text;
        ALTER TABLE ar.campaigns ADD COLUMN next_eligible_at timestamptz;
        ALTER TABLE ar.campaigns ADD COLUMN wait_started_at timestamptz;
        ALTER TABLE ar.campaigns ADD CONSTRAINT campaigns_wait_reason_code CHECK (
            wait_reason IS NULL OR wait_reason IN (
                'free_quota_exhausted', 'provider_quota_cooldown',
                'provider_quota_unknown', 'awaiting_quota_window'
            )
        );
        ALTER TABLE ar.campaigns ADD CONSTRAINT campaigns_wait_state CHECK (
            (wait_reason IS NULL AND wait_started_at IS NULL AND next_eligible_at IS NULL)
            OR (wait_reason IS NOT NULL AND wait_started_at IS NOT NULL)
        );
        GRANT UPDATE (final_earmark_micros, wait_reason, next_eligible_at, wait_started_at)
            ON ar.campaigns TO ar_control
    """)

    # --- Handbook ch.09 SS3.2 / ch.05: rate cards and shared quota windows --
    op.execute("""
        CREATE TABLE ar.model_rate_cards (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            provider_account_alias text NOT NULL CHECK (btrim(provider_account_alias) <> ''),
            provider text NOT NULL CHECK (btrim(provider) <> ''),
            model_id text NOT NULL CHECK (btrim(model_id) <> ''),
            feature text NOT NULL CHECK (btrim(feature) <> ''),
            pricing_version text NOT NULL CHECK (btrim(pricing_version) <> ''),
            currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
            input_rate numeric(38, 12) NOT NULL CHECK (input_rate >= 0),
            cached_input_rate numeric(38, 12) CHECK (cached_input_rate >= 0),
            output_rate numeric(38, 12) NOT NULL CHECK (output_rate >= 0),
            reasoning_rate numeric(38, 12) CHECK (reasoning_rate >= 0),
            per_operation_rate numeric(38, 12) NOT NULL DEFAULT 0 CHECK (per_operation_rate >= 0),
            billable_units jsonb NOT NULL CHECK (jsonb_typeof(billable_units) = 'object'
                AND billable_units ? 'input' AND billable_units ? 'output'),
            extras jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(extras) = 'object'),
            effective_from timestamptz NOT NULL,
            effective_until timestamptz,
            verified_at timestamptz,
            evidence_ref text NOT NULL CHECK (btrim(evidence_ref) <> ''),
            data_policy_ref text NOT NULL CHECK (btrim(data_policy_ref) <> ''),
            eligibility_evidence_ref text,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (provider_account_alias, model_id, feature, pricing_version),
            UNIQUE (id, pricing_version),
            CHECK (effective_until IS NULL OR effective_until > effective_from)
        );

        CREATE TABLE ar.provider_quota_windows (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            scope_key text NOT NULL CHECK (btrim(scope_key) <> ''),
            dimension text NOT NULL CHECK (btrim(dimension) <> ''),
            window_start timestamptz NOT NULL,
            window_end timestamptz NOT NULL,
            limit_units bigint,
            reserved_units bigint NOT NULL DEFAULT 0 CHECK (reserved_units >= 0),
            used_units bigint NOT NULL DEFAULT 0 CHECK (used_units >= 0),
            cooldown_until timestamptz,
            version bigint NOT NULL DEFAULT 0 CHECK (version >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (scope_key, dimension, window_start, window_end),
            CHECK (window_end > window_start),
            CHECK (limit_units IS NULL OR limit_units >= 0)
        );

        CREATE TRIGGER quota_window_identity BEFORE UPDATE ON ar.provider_quota_windows FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'id', 'scope_key', 'dimension', 'window_start', 'window_end', 'created_at'
        );

        GRANT SELECT ON ar.model_rate_cards TO ar_control;
        GRANT SELECT, INSERT ON ar.provider_quota_windows TO ar_control;
        GRANT UPDATE (reserved_units, used_units, cooldown_until, version, updated_at)
            ON ar.provider_quota_windows TO ar_control
    """)

    # --- Handbook ch.09 SS3.2: durable provider operations ------------------
    op.execute("""
        CREATE TABLE ar.provider_quota_operations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            logical_operation_key text NOT NULL CHECK (btrim(logical_operation_key) <> ''),
            provider_attempt_no integer NOT NULL CHECK (provider_attempt_no > 0),
            provider_account_alias text NOT NULL CHECK (btrim(provider_account_alias) <> ''),
            route_id text NOT NULL CHECK (btrim(route_id) <> ''),
            rate_card_id uuid NOT NULL,
            pricing_version text NOT NULL,
            request_digest ar.sha256 NOT NULL,
            reservation_id uuid NOT NULL,
            status text NOT NULL CHECK (status IN ('admitted', 'dispatching', 'settled', 'released', 'uncertain')),
            dispatch_fence bigint NOT NULL DEFAULT 0 CHECK (dispatch_fence >= 0),
            provider_request_id text,
            estimated_usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(estimated_usage) = 'object'),
            usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage) = 'object'),
            result_artifact_id uuid,
            invalid_result jsonb CHECK (invalid_result IS NULL OR jsonb_typeof(invalid_result) = 'object'),
            expires_at timestamptz,
            dispatched_at timestamptz,
            completed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (rate_card_id, pricing_version) REFERENCES ar.model_rate_cards (id, pricing_version),
            FOREIGN KEY (workspace_id, project_id, campaign_id, reservation_id)
                REFERENCES ar.budget_reservations (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, result_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, logical_operation_key, provider_attempt_no),
            UNIQUE (provider_account_alias, provider_request_id),
            CHECK (NOT (result_artifact_id IS NOT NULL AND invalid_result IS NOT NULL)),
            CHECK (status <> 'settled' OR result_artifact_id IS NOT NULL OR invalid_result IS NOT NULL),
            CHECK (
                (status = 'admitted' AND dispatched_at IS NULL AND completed_at IS NULL)
                OR (status = 'dispatching' AND dispatched_at IS NOT NULL AND completed_at IS NULL AND dispatch_fence > 0)
                OR (status = 'uncertain' AND dispatched_at IS NOT NULL AND completed_at IS NOT NULL)
                OR (status = 'settled' AND completed_at IS NOT NULL)
                OR (status = 'released' AND completed_at IS NOT NULL)
            )
        );
        CREATE INDEX quota_operations_by_status ON ar.provider_quota_operations
            (workspace_id, status, expires_at);

        CREATE TABLE ar.provider_quota_operation_dimensions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            operation_id uuid NOT NULL,
            dimension text NOT NULL CHECK (btrim(dimension) <> ''),
            quota_window_id uuid NOT NULL,
            reserved_units bigint NOT NULL CHECK (reserved_units >= 0),
            used_units bigint NOT NULL DEFAULT 0 CHECK (used_units >= 0),
            released_units bigint NOT NULL DEFAULT 0 CHECK (released_units >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, operation_id, dimension),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, operation_id)
                REFERENCES ar.provider_quota_operations (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (quota_window_id) REFERENCES ar.provider_quota_windows (id),
            UNIQUE (workspace_id, project_id, campaign_id, operation_id, quota_window_id)
        );

        CREATE FUNCTION ar.check_quota_dimension_window() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM ar.provider_quota_windows AS win
                WHERE win.id = NEW.quota_window_id AND win.dimension = NEW.dimension
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'quota operation dimension must match its quota window dimension';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER quota_dimension_window BEFORE INSERT ON ar.provider_quota_operation_dimensions
            FOR EACH ROW EXECUTE FUNCTION ar.check_quota_dimension_window();

        CREATE TRIGGER quota_operation_identity BEFORE UPDATE ON ar.provider_quota_operations FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'logical_operation_key', 'provider_attempt_no',
            'provider_account_alias', 'route_id', 'rate_card_id', 'pricing_version', 'request_digest',
            'reservation_id', 'created_at'
        );
        CREATE TRIGGER quota_dimension_identity BEFORE UPDATE ON ar.provider_quota_operation_dimensions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'operation_id', 'dimension', 'quota_window_id', 'created_at'
        );

        GRANT SELECT, INSERT ON ar.provider_quota_operations, ar.provider_quota_operation_dimensions TO ar_control;
        GRANT UPDATE (status, dispatch_fence, provider_request_id, usage, result_artifact_id, invalid_result,
            dispatched_at, completed_at, expires_at, updated_at) ON ar.provider_quota_operations TO ar_control;
        GRANT UPDATE (used_units, released_units, updated_at)
            ON ar.provider_quota_operation_dimensions TO ar_control
    """)

    # --- Data architecture M3/M6: the seven missing baseline tables ---------
    op.execute("""
        CREATE TABLE ar.users (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            issuer text NOT NULL,
            subject text NOT NULL,
            display_name text,
            email text,
            disabled_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (issuer, subject)
        );

        CREATE TABLE ar.sessions (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL,
            token_hash ar.sha256 NOT NULL,
            encrypted_tokens bytea,
            key_id text,
            csrf_token_hash ar.sha256,
            expires_at timestamptz NOT NULL,
            idle_expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            FOREIGN KEY (user_id) REFERENCES ar.users (id),
            UNIQUE (token_hash),
            CHECK (idle_expires_at <= expires_at),
            CHECK ((encrypted_tokens IS NULL) = (key_id IS NULL))
        );

        CREATE TABLE ar.memberships (
            workspace_id uuid NOT NULL,
            user_id uuid NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'developer', 'viewer')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, user_id),
            FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id),
            FOREIGN KEY (user_id) REFERENCES ar.users (id)
        );

        CREATE TABLE ar.task_dependencies (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            task_id uuid NOT NULL,
            depends_on_task_id uuid NOT NULL,
            PRIMARY KEY (workspace_id, project_id, campaign_id, task_id, depends_on_task_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, task_id)
                REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, depends_on_task_id)
                REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
            CHECK (task_id <> depends_on_task_id)
        );

        CREATE TABLE ar.hypotheses (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            agent_id uuid,
            task_id uuid,
            claim text NOT NULL,
            rationale text NOT NULL,
            uncertainty text,
            proposal jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(proposal) = 'object'),
            status text NOT NULL CHECK (status IN ('proposed', 'accepted', 'rejected', 'tested')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id)
                REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, task_id)
                REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)
        );

        CREATE TABLE ar.approvals (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            requested_by uuid NOT NULL,
            decided_by uuid,
            action_type text NOT NULL,
            action_sha256 ar.sha256 NOT NULL,
            action_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(action_payload) = 'object'),
            status text NOT NULL CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'consumed')),
            expires_at timestamptz NOT NULL,
            decided_at timestamptz,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (requested_by) REFERENCES ar.users (id),
            FOREIGN KEY (decided_by) REFERENCES ar.users (id),
            CHECK (
                (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL AND consumed_at IS NULL)
                OR (status IN ('approved', 'denied') AND decided_by IS NOT NULL AND decided_at IS NOT NULL
                    AND consumed_at IS NULL)
                OR (status = 'expired' AND consumed_at IS NULL)
                OR (status = 'consumed' AND decided_by IS NOT NULL AND decided_at IS NOT NULL
                    AND consumed_at IS NOT NULL)
            )
        );

        CREATE TABLE ar.audit_events (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            project_id uuid,
            actor_user_id uuid,
            actor_kind text NOT NULL,
            actor_ref text NOT NULL,
            action text NOT NULL,
            target_type text NOT NULL,
            target_id text NOT NULL,
            outcome text NOT NULL,
            request_id text,
            details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (actor_user_id) REFERENCES ar.users (id)
        );

        ALTER TABLE ar.campaigns ADD CONSTRAINT campaign_created_by_user_fk
            FOREIGN KEY (created_by) REFERENCES ar.users (id);
        ALTER TABLE ar.research_findings ADD CONSTRAINT finding_hypothesis_fk
            FOREIGN KEY (workspace_id, project_id, campaign_id, hypothesis_id)
            REFERENCES ar.hypotheses (workspace_id, project_id, campaign_id, id);

        CREATE INDEX sessions_user_expiry ON ar.sessions (user_id, expires_at);
        CREATE INDEX memberships_by_user ON ar.memberships (user_id, workspace_id);
        CREATE INDEX audit_by_time ON ar.audit_events (workspace_id, created_at DESC);

        CREATE TRIGGER user_identity BEFORE UPDATE ON ar.users FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns('id', 'issuer', 'subject', 'created_at');
        CREATE TRIGGER session_identity BEFORE UPDATE ON ar.sessions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'id', 'user_id', 'token_hash', 'encrypted_tokens', 'key_id', 'created_at'
        );
        CREATE TRIGGER membership_identity BEFORE UPDATE ON ar.memberships FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns('workspace_id', 'user_id', 'created_at');
        CREATE TRIGGER hypothesis_identity BEFORE UPDATE ON ar.hypotheses FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'agent_id', 'task_id', 'created_at'
        );
        CREATE TRIGGER approval_identity BEFORE UPDATE ON ar.approvals FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'requested_by', 'action_type',
            'action_sha256', 'action_payload', 'expires_at', 'created_at'
        );

        GRANT USAGE ON SCHEMA ar TO ar_identity;
        GRANT SELECT, INSERT, UPDATE ON ar.users, ar.sessions TO ar_identity;
        GRANT SELECT ON ar.memberships, ar.workspaces TO ar_identity;
        GRANT SELECT, INSERT, UPDATE ON ar.memberships TO ar_control;
        GRANT SELECT, INSERT, UPDATE ON ar.approvals TO ar_control;
        GRANT SELECT, INSERT ON ar.audit_events TO ar_control;
        GRANT SELECT ON ar.task_dependencies, ar.hypotheses TO ar_control;
        GRANT SELECT, INSERT, UPDATE ON ar.hypotheses TO ar_research;
        GRANT SELECT, INSERT ON ar.task_dependencies TO ar_research
    """)

    # Tenant-scoped tables: the established forced-RLS workspace policy.
    for table in (
        "ar.provider_quota_operations", "ar.provider_quota_operation_dimensions",
        "ar.memberships", "ar.task_dependencies", "ar.hypotheses", "ar.approvals", "ar.audit_events",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON {table} "
                   "USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context())")
    # Identity tables have no workspace context before login (data architecture
    # M6): access is a dedicated policy for the trusted identity role only.
    for table in ("ar.users", "ar.sessions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY identity_access ON {table} FOR ALL TO ar_identity "
                   "USING (true) WITH CHECK (true)")
    op.execute("CREATE POLICY identity_membership_lookup ON ar.memberships FOR SELECT TO ar_identity "
               "USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid)")
    # Global operator tables: no tenant column; the migration owner administers
    # them and the control mediator gets the narrow access granted above.
    for table in ("ar.model_rate_cards", "ar.provider_quota_windows"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY operator_admin ON {table} FOR ALL TO recursion_migrator "
                   "USING (true) WITH CHECK (true)")
    op.execute("CREATE POLICY control_read ON ar.model_rate_cards FOR SELECT TO ar_control USING (true)")
    op.execute("CREATE POLICY control_access ON ar.provider_quota_windows FOR ALL TO ar_control "
               "USING (true) WITH CHECK (true)")
    for table in ("ar.model_rate_cards", "ar.audit_events"):
        op.execute(f"CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION ar.reject_mutation()")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.provider_quota_operation_dimensions, ar.provider_quota_operations,
            ar.provider_quota_windows, ar.model_rate_cards;
        DROP FUNCTION ar.check_quota_dimension_window();
        ALTER TABLE ar.research_findings DROP CONSTRAINT finding_hypothesis_fk;
        ALTER TABLE ar.campaigns DROP CONSTRAINT campaign_created_by_user_fk;
        DROP TABLE ar.audit_events, ar.approvals, ar.hypotheses, ar.task_dependencies,
            ar.memberships, ar.sessions, ar.users;
        REVOKE USAGE ON SCHEMA ar FROM ar_identity;
        REVOKE SELECT ON ar.workspaces FROM ar_identity;
        REVOKE UPDATE (final_earmark_micros, wait_reason, next_eligible_at, wait_started_at)
            ON ar.campaigns FROM ar_control;
        ALTER TABLE ar.campaigns DROP CONSTRAINT campaigns_wait_state;
        ALTER TABLE ar.campaigns DROP CONSTRAINT campaigns_wait_reason_code;
        ALTER TABLE ar.campaigns
            DROP COLUMN wait_started_at, DROP COLUMN next_eligible_at,
            DROP COLUMN wait_reason, DROP COLUMN final_earmark_micros;
        DROP TRIGGER usage_ledger_zero_delta_provenance ON ar.usage_ledger;
        DROP FUNCTION ar.check_usage_ledger_charge_class();
        ALTER TABLE ar.usage_ledger DROP CONSTRAINT usage_ledger_entry_signs;
        ALTER TABLE ar.usage_ledger ADD CONSTRAINT usage_ledger_check CHECK (
            (entry_type = 'reserve' AND reserved_delta_micros > 0 AND spent_delta_micros = 0)
            OR (entry_type = 'settle' AND reserved_delta_micros <= 0 AND spent_delta_micros >= 0)
            OR (entry_type = 'release' AND reserved_delta_micros < 0 AND spent_delta_micros = 0)
            OR (entry_type = 'adjust' AND reserved_delta_micros = 0 AND spent_delta_micros <> 0)
        );
        ALTER TABLE ar.usage_ledger DROP COLUMN actual_charge_status;
        DROP TRIGGER reservation_identity ON ar.budget_reservations;
        ALTER TABLE ar.budget_reservations DROP CONSTRAINT budget_reservations_charge_amount;
        ALTER TABLE ar.budget_reservations DROP CONSTRAINT budget_reservations_zero_provenance;
        ALTER TABLE ar.budget_reservations ADD CONSTRAINT budget_reservations_check
            CHECK (reserved_amount_micros > 0);
        ALTER TABLE ar.budget_reservations DROP COLUMN charge_class;
        CREATE TRIGGER reservation_identity BEFORE UPDATE ON ar.budget_reservations FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'operation_key', 'category',
            'reserved_amount_micros', 'rate_card_version', 'usage_estimate', 'created_at'
        )
    """)
