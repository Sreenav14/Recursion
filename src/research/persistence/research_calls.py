"""Reserve campaign spend and persist model results before graph replay."""

import json

from ..intelligence.gateway_errors import GatewayError, ProviderRateLimit
from ..intelligence.pricing import quote as price_quote
from ..kernel import fingerprint
from .jobs import PostgresJobs


class DraftResearchStopped(RuntimeError):
    pass


class PostgresResearchCalls:
    def __init__(self, connect, scope, campaign, runtime):
        self._jobs = PostgresJobs(connect, scope)
        self._scope = scope
        self._identity = scope.workspace_id, scope.project_id, campaign
        self._runtime = runtime

    def invoke(self, route, operation, request, contract):
        identity = self._identity
        digest = fingerprint([
            route, request.kind, request.objective,
            request.baseline.model_dump(mode="json") if request.baseline else None,
            request.task.model_dump(mode="json") if request.task else None,
        ])
        with self._jobs._transaction() as cursor:
            cursor.execute("""
                SELECT request_sha256, value FROM ar.research_call_results
                WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
            """, (*identity, operation))
            cached = cursor.fetchone()
            if cached is not None:
                if cached[0] != digest:
                    raise DraftResearchStopped("model_request_changed")
                return contract.model_validate(cached[1])
            cursor.execute("""
                SELECT status FROM ar.budget_reservations
                WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
            """, (*identity, operation))
            previous = cursor.fetchone()
            if previous is not None:
                if previous[0] in ("reserved", "uncertain"):
                    self._mark_uncertain(cursor, operation)
                    blocked = "model_outcome_uncertain"
                else:
                    blocked = "model_request_failed"
            else:
                blocked = None
        if blocked:
            raise DraftResearchStopped(blocked)

        reservation = None
        admitted = None

        def reserve(quote, card, now):
            nonlocal reservation, admitted
            charge_class = card.route(route).charge_class
            amount = max(1, quote) if charge_class == "metered" else quote
            with self._jobs._transaction() as cursor:
                cursor.execute("""
                    SELECT c.status, c.budget_limit_micros - c.reserved_micros - c.spent_micros, r.status, p.status
                    FROM ar.campaigns c
                    JOIN ar.draft_research r ON (r.workspace_id, r.project_id, r.campaign_id) =
                        (c.workspace_id, c.project_id, c.id)
                    JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                    WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s) FOR UPDATE OF c, r
                """, identity)
                available = cursor.fetchone()
                if available is None or available[0] != "draft" or available[3] != "active":
                    raise DraftResearchStopped("draft_closed")
                if available[2] != "running":
                    raise DraftResearchStopped("research_paused")
                if amount > available[1]:
                    raise DraftResearchStopped("campaign_budget_exhausted")
                cursor.execute("""
                    INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id,
                        operation_key, category, reserved_amount_micros, status, rate_card_version, charge_class)
                    VALUES (%s, %s, %s, %s, 'research', %s, 'reserved', %s, %s) RETURNING id
                """, (*identity, operation, amount, card.version, charge_class))
                reservation = cursor.fetchone()[0]
                cursor.execute("""
                    UPDATE ar.campaigns SET reserved_micros = reserved_micros + %s
                    WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, (amount, *identity))
                self._ledger(cursor, reservation, operation, "reserve", amount, 0, {}, "estimated")
            admitted = card, now

        with self._runtime.ledger.capture() as usage:
            try:
                reply = self._runtime.gateway.invoke(route, request, scope=self._scope,
                                                     operation_key=operation, reserve_spend=reserve)
            except GatewayError as error:
                if reservation is not None:
                    if usage or isinstance(error, ProviderRateLimit):
                        card, at = admitted
                        cost = sum(item.provider_charge_micros if item.provider_charge_micros is not None
                                   else price_quote(card, route, item, at=at) for item in usage)
                        self.settle(operation, cost, usage, release=not usage)
                    else:
                        with self._jobs._transaction() as cursor:
                            self._mark_uncertain(cursor, operation)
                        raise DraftResearchStopped("model_outcome_uncertain") from None
                raise DraftResearchStopped("model_request_failed") from None
        result = contract.model_validate(reply.result)
        cost = reply.usage.provider_charge_micros
        self.settle(operation, reply.cost_micros if cost is None else cost, [reply.usage],
                    cached=(digest, result.model_dump(mode="json")))
        return result

    def _mark_uncertain(self, cursor, operation):
        cursor.execute("""
            UPDATE ar.budget_reservations SET status = 'uncertain'
            WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
                AND status = 'reserved'
        """, (*self._identity, operation))

    def _ledger(self, cursor, reservation, operation, entry, reserved, spent, usage, charge_status):
        cursor.execute("""
            INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id,
                entry_key, entry_type, reserved_delta_micros, spent_delta_micros, usage, actual_charge_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        """, (*self._identity, reservation, f"{operation}:{entry}", entry, reserved, spent,
              json.dumps(usage), charge_status))

    def settle(self, operation, cost, usage=(), *, cached=None, release=False, verified=False, uncertain_only=False):
        identity = self._identity
        with self._jobs._transaction() as cursor:
            cursor.execute("""
                SELECT id FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
            """, identity)
            if cursor.fetchone() is None:
                return False
            cursor.execute("""
                UPDATE ar.budget_reservations
                SET status = %s, settled_amount_micros = %s, closed_at = clock_timestamp()
                WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
                    AND status IN ('reserved', 'uncertain')
                    AND (NOT %s OR status = 'uncertain')
                RETURNING id, reserved_amount_micros
            """, ("released" if release else "settled", cost, *identity, operation, uncertain_only))
            row = cursor.fetchone()
            if row is None:
                return False
            reservation, amount = row
            cursor.execute("""
                UPDATE ar.campaigns SET reserved_micros = reserved_micros - %s, spent_micros = spent_micros + %s
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (amount, cost, *identity))
            evidence = {"prompt_tokens": sum(item.prompt_tokens for item in usage),
                        "completion_tokens": sum(item.completion_tokens for item in usage)}
            confirmed = verified or (usage and all(item.provider_charge_micros is not None for item in usage))
            charge = ("confirmed_billed" if cost else "confirmed_zero") if confirmed else "estimated"
            self._ledger(cursor, reservation, operation, "release" if release else "settle", -amount, cost,
                         evidence, charge)
            if cached is not None:
                cursor.execute("""
                    INSERT INTO ar.research_call_results (workspace_id, project_id, campaign_id, operation_key,
                        reservation_id, request_sha256, value) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                """, (*identity, operation, reservation, cached[0], json.dumps(cached[1])))
            return True
