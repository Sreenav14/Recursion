"""Shared PostgreSQL verification of free-only provider routes."""

import json

from .gateway_errors import PricingError, RouteIneligibleError


def require_verified_zero_rate(cursor, *, account, route, model, feature, pricing_version,
                               expires_at, data_policy_ref, eligibility_ref, approved_contract=None, lock=True):
    if lock:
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


def require_metered_objective_rate(cursor, route, rate, version, *, lock=True):
    if lock:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research-quota:{route.provider}",))
    cursor.execute("""
        SELECT p.id, p.billable_units->'max_input_tokens'
        FROM ar.model_rate_cards p
        WHERE (p.provider_account_alias, p.model_id, p.feature, p.pricing_version) = (%s, %s, %s, %s)
          AND p.currency = 'USD' AND (p.input_rate > 0 OR p.output_rate > 0)
          AND p.input_rate = %s AND p.output_rate = %s
          AND (p.cached_input_rate IS NULL OR p.cached_input_rate = p.input_rate)
          AND (p.reasoning_rate IS NULL OR p.reasoning_rate = p.output_rate)
          AND p.per_operation_rate = 0 AND p.extras = '{}'::jsonb
          AND p.effective_from <= clock_timestamp() AND (p.effective_until IS NULL OR p.effective_until > clock_timestamp())
          AND p.verified_at <= clock_timestamp() AND clock_timestamp() < %s
          AND (p.evidence_ref, p.data_policy_ref, p.eligibility_evidence_ref) = (%s, %s, %s)
          AND p.billable_units @> '{"objective_research":true,"objective_metered":true,"input":"tokens_per_1000","output":"tokens_per_1000"}'::jsonb
          AND NOT EXISTS (SELECT FROM ar.provider_route_suspensions s
               WHERE (s.provider_account_alias, s.route_id) = (p.provider_account_alias, %s))
    """, (route.provider, route.model, route.feature, version, rate.input_micros_per_1k_tokens,
          rate.output_micros_per_1k_tokens, route.expires_at, rate.evidence_ref,
          route.data_policy_ref, route.capability_evidence_ref, route.route_id))
    approval = cursor.fetchone()
    if approval is None or type(approval[1]) is not int or not 1 <= approval[1] <= 200_000:
        raise PricingError("The exact paid objective route requires current pricing and a verified provider input cap.")
    return approval
