"""Recognize the official minimum-query-count policy."""

from alembic import op

revision = "0035_retrieval_constraints"
down_revision = "0034_holdout_release"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.supports_retrieval_constraints(policy jsonb)
        RETURNS boolean LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog, pg_temp AS $$
            SELECT policy - 'minimum_queries' - 'maximum_p95_query_ms' = '{}'::jsonb
              AND (NOT (policy ? 'minimum_queries') OR CASE
                WHEN
                    jsonb_typeof(policy->'minimum_queries') = 'number'
                    AND (policy->>'minimum_queries') ~ '^[1-9][0-9]{0,4}$'
                THEN (policy->>'minimum_queries')::integer BETWEEN 1 AND 10000
                ELSE false END)
              AND (NOT (policy ? 'maximum_p95_query_ms') OR CASE
                WHEN jsonb_typeof(policy->'maximum_p95_query_ms') = 'number'
                THEN (policy->>'maximum_p95_query_ms')::numeric > 0
                 AND (policy->>'maximum_p95_query_ms')::numeric <= 120000
                ELSE false END)
        $$;
        REVOKE ALL ON FUNCTION ar.supports_retrieval_constraints(jsonb) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.supports_retrieval_constraints(jsonb) TO ar_control, ar_evaluator
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.supports_retrieval_constraints(jsonb)")
