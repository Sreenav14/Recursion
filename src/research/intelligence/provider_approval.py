"""Shared PostgreSQL verification of free-only provider routes."""

import json

from .gateway_errors import PricingError, RouteIneligibleError


def require_verified_zero_rate(cursor, *, account, route, model, feature, pricing_version,
                               expires_at, data_policy_ref, eligibility_ref, approved_contract=None):
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research-quota:{account}",))
    cursor.execute("""
        SELECT 1 FROM ar.provider_route_suspensions
        WHERE (provider_account_alias, route_id) = (%s, %s)
    """, (account, route))
    if cursor.fetchone() is not None:
        raise RouteIneligibleError("The durable provider route is suspended.")
    cursor.execute("""
        SELECT id FROM ar.model_rate_cards
        WHERE (provider_account_alias, model_id, feature, pricing_version) = (%s, %s, %s, %s)
            AND currency = 'USD' AND input_rate = 0 AND output_rate = 0
            AND coalesce(cached_input_rate, 0) = 0 AND coalesce(reasoning_rate, 0) = 0
            AND per_operation_rate = 0 AND extras = '{}'::jsonb
            AND effective_from <= clock_timestamp()
            AND (effective_until IS NULL OR effective_until > clock_timestamp())
            AND verified_at <= clock_timestamp() AND clock_timestamp() < %s AND data_policy_ref = %s
            AND eligibility_evidence_ref = %s AND billable_units @> %s::jsonb
    """, (account, model, feature, pricing_version, expires_at, data_policy_ref,
          eligibility_ref, json.dumps(approved_contract or {})))
    pricing = cursor.fetchone()
    if pricing is None:
        raise PricingError("The verified zero-cost rate is absent from the durable rate catalog.")
    return pricing[0]
