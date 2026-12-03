"""Recognize query error-rate and provider-cost ceilings."""

from alembic import op

revision = "0037_query_eligibility"
down_revision = "0036_embedding_shared_quota"
branch_labels = None
depends_on = None


_BASE_POLICY = """
    (NOT (policy ? 'minimum_queries') OR CASE
        WHEN jsonb_typeof(policy->'minimum_queries') = 'number'
          AND (policy->>'minimum_queries') ~ '^[1-9][0-9]{0,4}$'
        THEN (policy->>'minimum_queries')::integer BETWEEN 1 AND 10000 ELSE false END)
    AND (NOT (policy ? 'maximum_p95_query_ms') OR CASE
        WHEN jsonb_typeof(policy->'maximum_p95_query_ms') = 'number'
        THEN (policy->>'maximum_p95_query_ms')::numeric > 0
          AND (policy->>'maximum_p95_query_ms')::numeric <= 120000 ELSE false END)
"""


def upgrade():
    op.execute(f"""
        CREATE OR REPLACE FUNCTION ar.supports_retrieval_constraints(policy jsonb)
        RETURNS boolean LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog, pg_temp AS $$
            SELECT jsonb_typeof(policy) = 'object'
              AND policy - 'minimum_queries' - 'maximum_p95_query_ms'
                  - 'maximum_query_error_rate' - 'maximum_query_provider_cost_micros' = '{{}}'::jsonb
              AND {_BASE_POLICY}
              AND (NOT (policy ? 'maximum_query_error_rate') OR CASE
                WHEN jsonb_typeof(policy->'maximum_query_error_rate') = 'number'
                THEN (policy->>'maximum_query_error_rate')::numeric BETWEEN 0 AND 1 ELSE false END)
              AND (NOT (policy ? 'maximum_query_provider_cost_micros') OR CASE
                WHEN jsonb_typeof(policy->'maximum_query_provider_cost_micros') = 'number'
                  AND (policy->>'maximum_query_provider_cost_micros') ~ '^(0|[1-9][0-9]{{0,12}})$'
                THEN (policy->>'maximum_query_provider_cost_micros')::bigint <= 1000000000000 ELSE false END)
        $$
    """)


def downgrade():
    op.execute(f"""
        CREATE OR REPLACE FUNCTION ar.supports_retrieval_constraints(policy jsonb)
        RETURNS boolean LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog, pg_temp AS $$
            SELECT policy - 'minimum_queries' - 'maximum_p95_query_ms' = '{{}}'::jsonb AND {_BASE_POLICY}
        $$
    """)
