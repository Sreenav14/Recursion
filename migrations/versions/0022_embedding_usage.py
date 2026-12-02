"""Record durable embedding admission, settlement, and reusable batch vectors."""

from alembic import op

revision = "0022_embedding_usage"
down_revision = "0021_knowledge_queue"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.embedding_daily_quota (
            route ar.sha256 NOT NULL,
            day date NOT NULL,
            requests bigint NOT NULL CHECK (requests >= 0),
            tokens bigint NOT NULL CHECK (tokens >= 0),
            cost_micros ar.usd_micros NOT NULL,
            PRIMARY KEY (route, day)
        );
        CREATE TABLE ar.embedding_operations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            operation_key ar.sha256 NOT NULL,
            build_sha256 ar.sha256,
            route ar.sha256 NOT NULL,
            quota_day date NOT NULL,
            reserved_tokens bigint NOT NULL CHECK (reserved_tokens > 0),
            reserved_micros ar.usd_micros NOT NULL,
            input_micros_per_million ar.usd_micros NOT NULL,
            settled_tokens bigint CHECK (settled_tokens >= 0),
            settled_micros ar.usd_micros,
            token_source text CHECK (token_source IN ('provider', 'reservation', 'operator')),
            vectors bytea,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, operation_key),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (route, quota_day) REFERENCES ar.embedding_daily_quota (route, day),
            CHECK ((settled_tokens IS NULL) = (settled_micros IS NULL)),
            CHECK ((token_source IS NULL) = (settled_tokens IS NULL)),
            CHECK (vectors IS NULL OR (build_sha256 IS NOT NULL AND settled_tokens IS NOT NULL))
        );
        ALTER TABLE ar.embedding_operations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.embedding_operations FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.embedding_operations
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE INDEX pending_embedding_builds ON ar.embedding_operations (workspace_id, project_id, build_sha256)
            WHERE settled_tokens IS NULL AND build_sha256 IS NOT NULL;
        GRANT SELECT ON ar.embedding_operations TO ar_control;

        CREATE FUNCTION ar.reserve_embedding(
            p_workspace uuid, p_project uuid, p_key ar.sha256, p_build ar.sha256, p_route ar.sha256,
            p_tokens bigint, p_micros bigint, p_input_rate bigint,
            p_max_requests bigint, p_max_tokens bigint, p_max_micros bigint
        ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE bucket_date date := (clock_timestamp() AT TIME ZONE 'UTC')::date;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'embedding workspace context is missing or mismatched' USING ERRCODE = '42501';
            END IF;
            IF p_tokens <= 0 OR p_micros < 0 OR p_input_rate < 0
                OR p_max_requests <= 0 OR p_max_tokens <= 0 OR p_max_micros < 0 THEN
                RAISE EXCEPTION 'invalid embedding reservation' USING ERRCODE = '22023';
            END IF;
            INSERT INTO ar.embedding_daily_quota (route, day, requests, tokens, cost_micros)
            VALUES (p_route, bucket_date, 0, 0, 0) ON CONFLICT DO NOTHING;
            UPDATE ar.embedding_daily_quota SET requests = requests + 1,
                tokens = tokens + p_tokens, cost_micros = cost_micros + p_micros
            WHERE (route, day) = (p_route, bucket_date) AND requests < p_max_requests
                AND tokens <= p_max_tokens - p_tokens AND cost_micros <= p_max_micros - p_micros;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO ar.embedding_operations (workspace_id, project_id, operation_key, build_sha256,
                route, quota_day, reserved_tokens, reserved_micros, input_micros_per_million)
            VALUES (p_workspace, p_project, p_key, p_build, p_route, bucket_date, p_tokens, p_micros, p_input_rate);
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.settle_embedding(
            p_workspace uuid, p_project uuid, p_key ar.sha256, p_tokens bigint, p_micros bigint,
            p_source text, p_vectors bytea, p_archive ar.sha256
        ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE admission ar.embedding_operations;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'embedding workspace context is missing or mismatched' USING ERRCODE = '42501';
            END IF;
            IF p_tokens < 0 OR p_micros < 0 OR (p_archive IS NOT NULL AND p_source <> 'operator') THEN
                RAISE EXCEPTION 'invalid embedding settlement' USING ERRCODE = '22023';
            END IF;
            SELECT * INTO admission FROM ar.embedding_operations
            WHERE (workspace_id, project_id, operation_key) = (p_workspace, p_project, p_key)
                AND settled_tokens IS NULL FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            UPDATE ar.embedding_daily_quota SET tokens = tokens - admission.reserved_tokens + p_tokens,
                cost_micros = cost_micros - admission.reserved_micros + p_micros
            WHERE (route, day) = (admission.route, admission.quota_day);
            UPDATE ar.embedding_operations SET settled_tokens = p_tokens, settled_micros = p_micros,
                token_source = p_source, vectors = p_vectors, operation_key = coalesce(p_archive, p_key)
            WHERE (workspace_id, project_id, operation_key) = (p_workspace, p_project, p_key);
            RETURN true;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.reserve_embedding(uuid, uuid, ar.sha256, ar.sha256, ar.sha256,
            bigint, bigint, bigint, bigint, bigint, bigint) FROM PUBLIC;
        REVOKE ALL ON FUNCTION ar.settle_embedding(uuid, uuid, ar.sha256, bigint, bigint, text, bytea, ar.sha256)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.reserve_embedding(uuid, uuid, ar.sha256, ar.sha256, ar.sha256,
            bigint, bigint, bigint, bigint, bigint, bigint) TO ar_control;
        GRANT EXECUTE ON FUNCTION ar.settle_embedding(uuid, uuid, ar.sha256, bigint, bigint, text, bytea, ar.sha256)
            TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.settle_embedding(uuid, uuid, ar.sha256, bigint, bigint, text, bytea, ar.sha256);
        DROP FUNCTION ar.reserve_embedding(uuid, uuid, ar.sha256, ar.sha256, ar.sha256,
            bigint, bigint, bigint, bigint, bigint, bigint);
        DROP TABLE ar.embedding_operations;
        DROP TABLE ar.embedding_daily_quota
    """)
