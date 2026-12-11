"""Reserve campaign spend and persist model results before graph replay."""

import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from pydantic import ValidationError

from ..intelligence.gateway_errors import GatewayError, PricingError, ProviderRateLimit, QuotaExhausted, UnknownQuotaLimit
from ..intelligence.postgres_quota import lock_request_token_windows, settled_units
from ..intelligence.pricing import quote as price_quote
from ..intelligence.provider_approval import require_verified_zero_rate
from ..kernel import fingerprint
from .jobs import PostgresJobs

MAX_PROVIDER_ATTEMPTS = 3
MAX_MODEL_TOKENS_PER_ROUND = 32_000
MAX_MODEL_ATTEMPTS_PER_ROUND = 15
MAX_TOOL_CALLS_PER_ROUND = 4
MAX_PROVIDER_SECONDS_PER_ROUND = 300


def _check_cumulative_budget(cursor, identity, rounds, estimated_tokens):
    cursor.execute("""
        SELECT count(*), coalesce(sum(GREATEST(coalesce((estimated_usage->>'tokens')::bigint, 0),
            coalesce((usage->>'total_tokens')::bigint, 0))), 0),
            coalesce(sum(extract(epoch FROM (completed_at - dispatched_at))), 0)
        FROM ar.provider_quota_operations
        WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
    """, identity)
    attempts, tokens, provider_seconds = cursor.fetchone()
    if (attempts >= rounds * MAX_MODEL_ATTEMPTS_PER_ROUND
            or tokens + estimated_tokens > rounds * MAX_MODEL_TOKENS_PER_ROUND
            or provider_seconds >= rounds * MAX_PROVIDER_SECONDS_PER_ROUND):
        raise DraftResearchStopped("campaign_resource_limit")


def _audit_tool(cursor, identity, request, context_digest, rounds):
    task = request.task
    if task is None or not task.spec.tool_names:
        return
    if len(task.spec.tool_names) != 1 or task.spec.max_tool_calls != 1:
        raise DraftResearchStopped("research_tool_grant_changed")
    tool = task.spec.tool_names[0]
    ids = (*identity, task.id)
    cursor.execute("""
        SELECT tool_name, context_sha256 FROM ar.research_tool_audit
        WHERE (workspace_id, project_id, campaign_id, task_id) = (%s, %s, %s, %s)
    """, ids)
    existing = cursor.fetchone()
    if existing is not None and existing != (tool, context_digest):
        raise DraftResearchStopped("research_tool_grant_changed")
    if existing is None:
        cursor.execute("""
            SELECT count(*) FROM ar.research_tool_audit
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
        """, identity)
        if cursor.fetchone()[0] >= rounds * MAX_TOOL_CALLS_PER_ROUND:
            raise DraftResearchStopped("campaign_resource_limit")
    refs = [
        {"source_version": str(item.source_version_id), "chunk": item.chunk_id, "sha256": item.excerpt_sha256}
        for item in task.development_sources or ()
    ]
    refs.extend({"experiment": str(item.experiment_id)} for item in task.development_history or ())
    refs.extend({"finding": str(item.finding_id), "campaign": str(item.campaign_id), "revision": item.revision}
                for item in task.project_findings or ())
    refs.extend({"task": str(item.task_id)} for item in task.development_findings or ())
    if task.retrieval_evidence is not None:
        refs.extend({"development_query": item.query_id} for item in task.retrieval_evidence.misses)
    encoded_refs = json.dumps(refs)
    cursor.execute("""
        SELECT t.id
        FROM ar.tasks t JOIN ar.agents a ON (a.workspace_id, a.project_id, a.campaign_id, a.id) =
            (t.workspace_id, t.project_id, t.campaign_id, t.agent_id)
        WHERE (t.workspace_id, t.project_id, t.campaign_id, t.id) = (%s, %s, %s, %s)
            AND t.agent_id = %s AND t.status = 'running' AND a.status = 'active'
            AND (a.approved_grants->'tool_names') ? %s
            AND NOT EXISTS (SELECT FROM jsonb_array_elements(%s::jsonb) AS refs(item)
                WHERE item ? 'source_version' AND NOT EXISTS (
                    SELECT FROM ar.source_versions v JOIN ar.sources s
                        ON (s.workspace_id, s.project_id, s.id) = (v.workspace_id, v.project_id, v.source_id)
                    WHERE (v.workspace_id, v.project_id, v.id) = (t.workspace_id, t.project_id, (item->>'source_version')::uuid)
                        AND s.status = 'active' AND v.status = 'ready'))
            AND NOT EXISTS (SELECT FROM jsonb_array_elements(%s::jsonb) AS refs(item)
                WHERE item ? 'finding' AND NOT EXISTS (
                    SELECT FROM ar.research_findings f
                    WHERE (f.workspace_id, f.project_id, f.campaign_id, f.id) =
                        (t.workspace_id, t.project_id, (item->>'campaign')::uuid, (item->>'finding')::uuid)
                        AND f.status = 'active' AND f.revision = (item->>'revision')::integer
                        AND f.evaluation_id IS NULL AND f.agent_id IS NOT NULL))
    """, (*ids, task.agent_id, tool, encoded_refs, encoded_refs))
    if cursor.fetchone() != (task.id,):
        raise DraftResearchStopped("research_tool_grant_changed")
    if existing is None:
        cursor.execute("""
            INSERT INTO ar.research_tool_audit
                (workspace_id, project_id, campaign_id, task_id, tool_name, context_sha256, evidence_refs)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        """, (*ids, tool, context_digest, encoded_refs))


def _rate_limit_due(error, attempt, now, operation):
    if error.cooldown_until is not None and error.cooldown_until > now:
        return error.cooldown_until
    if error.retry_after_seconds is not None and 0 < error.retry_after_seconds <= 86400:
        return now + timedelta(seconds=error.retry_after_seconds)
    if error.retry_after_seconds is not None and error.retry_after_seconds > 86400:
        return None
    jitter_ms = int.from_bytes(sha256(operation.encode()).digest()[:2], "big") % 5000
    return now + timedelta(seconds=15 * 2 ** (attempt - 1), milliseconds=jitter_ms)


class DraftResearchStopped(RuntimeError):
    def __init__(self, reason, *, retry_at=None):
        super().__init__(reason)
        self.retry_at = retry_at


class PostgresResearchCalls:
    def __init__(self, connect, scope, campaign, runtime, *, control_version=None):
        self._jobs = PostgresJobs(connect, scope)
        self._scope = scope
        self._identity = scope.workspace_id, scope.project_id, campaign
        self._runtime = runtime
        self._control_version = control_version

    def invoke(self, route, operation, request, contract):
        identity = self._identity
        digest = self._runtime.gateway.operation_digest(route, request)
        with self._jobs._transaction() as cursor:
            cursor.execute("""
                SELECT request_sha256, value, digest_version FROM ar.research_call_results
                WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
            """, (*identity, operation))
            cached = cursor.fetchone()
            if cached is not None:
                stored_digest, value, version = cached
                comparison = digest if version == 3 else None
                if version == 2 and request.max_output_tokens is None:
                    comparison = request.operation_digest(route)
                if version == 1 and request.max_output_tokens is None:
                    comparison = fingerprint([
                        route, request.kind, request.objective,
                        request.baseline.model_dump(mode="json") if request.baseline else None,
                        request.task.model_dump(mode="json", exclude={
                            "development_history", "development_sources", "development_findings", "project_findings",
                        }) if request.task and not any((request.task.development_history, request.task.development_sources,
                                                        request.task.development_findings)) else None,
                    ])
                if stored_digest != comparison:
                    raise DraftResearchStopped("model_request_changed")
                return contract.model_validate(value)
            cursor.execute("""
                SELECT provider_attempt_no, status, request_digest, invalid_result->>'reason',
                       expires_at, expires_at > clock_timestamp()
                FROM ar.provider_quota_operations
                WHERE (workspace_id, project_id, campaign_id, logical_operation_key) = (%s, %s, %s, %s)
                ORDER BY provider_attempt_no DESC LIMIT 1
            """, (*identity, operation))
            last = cursor.fetchone()
            attempt = 1
            if last is not None and last[1] == "released" and last[3] == "provider_rate_limit":
                if last[2] != digest:
                    raise DraftResearchStopped("model_request_changed")
                if last[0] >= MAX_PROVIDER_ATTEMPTS:
                    raise DraftResearchStopped("provider_retry_exhausted")
                if last[4] is None or last[5]:
                    raise DraftResearchStopped("quota_exhausted", retry_at=last[4])
                attempt = last[0] + 1
            elif last is not None:
                attempt = last[0]
            reservation_key = operation if attempt == 1 else f"{operation}#attempt-{attempt}"
            cursor.execute("""
                SELECT status FROM ar.budget_reservations
                WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
            """, (*identity, reservation_key))
            previous = cursor.fetchone()
            if previous is not None:
                if previous[0] in ("reserved", "uncertain"):
                    self._mark_uncertain(cursor, reservation_key)
                    blocked = "model_outcome_uncertain"
                else:
                    blocked = "model_request_failed"
            else:
                blocked = None
        if blocked:
            raise DraftResearchStopped(blocked)

        reservation = None
        admitted = None

        def reserve(model_route, card, now, estimated_tokens, quote):
            nonlocal reservation, admitted
            charge_class = card.route(route).charge_class
            if charge_class != "verified_zero" or quote != 0:
                raise PricingError("Durable draft research requires a verified zero-cost rate.")
            with self._jobs._transaction() as cursor:
                cursor.execute("""
                    SELECT c.status, c.budget_limit_micros - c.reserved_micros - c.spent_micros,
                           r.status, p.status, r.control_version, r.max_rounds, r.work_deadline <= clock_timestamp()
                    FROM ar.campaigns c
                    JOIN ar.draft_research r ON (r.workspace_id, r.project_id, r.campaign_id) =
                        (c.workspace_id, c.project_id, c.id)
                    JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                    WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s) FOR UPDATE OF c, r
                """, identity)
                available = cursor.fetchone()
                if available is None or available[0] != "draft" or available[3] != "active":
                    raise DraftResearchStopped("draft_closed")
                if available[2] != "running" or (
                    self._control_version is not None and available[4] != self._control_version
                ):
                    raise DraftResearchStopped("research_paused")
                if available[6]:
                    raise DraftResearchStopped("wall_time_limit")
                if available[1] < 0:
                    raise DraftResearchStopped("campaign_budget_exhausted")
                cursor.execute("""
                    SELECT 1 FROM ar.budget_reservations
                    WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
                """, (*identity, reservation_key))
                if cursor.fetchone() is not None:
                    raise DraftResearchStopped("model_outcome_uncertain")
                _check_cumulative_budget(cursor, identity, available[5], estimated_tokens)
                _audit_tool(cursor, identity, request, digest, available[5])
                pricing = require_verified_zero_rate(
                    cursor, account=model_route.provider, route=route, model=model_route.model,
                    feature=model_route.feature, pricing_version=card.version, expires_at=model_route.expires_at,
                    data_policy_ref=model_route.data_policy_ref, eligibility_ref=model_route.capability_evidence_ref,
                )
                windows = lock_request_token_windows(cursor, model_route.provider, estimated_tokens)
                cursor.execute("""
                    INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id,
                        operation_key, category, reserved_amount_micros, status, rate_card_version, charge_class)
                    VALUES (%s, %s, %s, %s, 'research', %s, 'reserved', %s, %s) RETURNING id
                """, (*identity, reservation_key, 0, card.version, charge_class))
                reservation = cursor.fetchone()[0]
                self._ledger(cursor, reservation, reservation_key, "reserve", 0, 0, {}, "estimated")
                cursor.execute("""
                    INSERT INTO ar.provider_quota_operations (
                        workspace_id, project_id, campaign_id, logical_operation_key, provider_attempt_no,
                        provider_account_alias, route_id, rate_card_id, pricing_version, request_digest,
                        reservation_id, status, dispatch_fence, estimated_usage, dispatched_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'dispatching', 1, %s::jsonb,
                            clock_timestamp())
                    RETURNING id
                """, (*identity, operation, attempt, model_route.provider, route, pricing, card.version, digest,
                      reservation, json.dumps({"requests": 1, "tokens": estimated_tokens})))
                operation_id = cursor.fetchone()[0]
                for dimension, window_id, units in windows:
                    cursor.execute("""
                        INSERT INTO ar.provider_quota_operation_dimensions
                            (workspace_id, project_id, campaign_id, operation_id, dimension, quota_window_id,
                             reserved_units) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, (*identity, operation_id, dimension, window_id, units))
                    cursor.execute("""
                        UPDATE ar.provider_quota_windows SET reserved_units = reserved_units + %s,
                            version = version + 1, updated_at = clock_timestamp() WHERE id = %s
                    """, (units, window_id))
            admitted = card, now

        with self._runtime.ledger.capture() as usage:
            try:
                reply = self._runtime.gateway.invoke(route, request, scope=self._scope,
                                                     operation_key=reservation_key, admit_operation=reserve)
            except GatewayError as error:
                if reservation is not None:
                    if isinstance(error, ProviderRateLimit) and not usage:
                        due = _rate_limit_due(error, attempt, datetime.now(timezone.utc), operation)
                        if not self.settle(reservation_key, 0, release=True, rate_limit=True, retry_at=due):
                            raise DraftResearchStopped("model_outcome_uncertain") from None
                        if attempt >= MAX_PROVIDER_ATTEMPTS:
                            raise DraftResearchStopped("provider_retry_exhausted") from None
                        raise DraftResearchStopped("quota_exhausted", retry_at=due) from None
                    if usage or isinstance(error, ProviderRateLimit):
                        card, at = admitted
                        cost = sum(item.provider_charge_micros if item.provider_charge_micros is not None
                                   else price_quote(card, route, item, at=at) for item in usage)
                        if not self.settle(reservation_key, cost, usage):
                            raise DraftResearchStopped("model_outcome_uncertain") from None
                    else:
                        with self._jobs._transaction() as cursor:
                            self._mark_uncertain(cursor, reservation_key)
                        raise DraftResearchStopped("model_outcome_uncertain") from None
                if isinstance(error, QuotaExhausted):
                    raise DraftResearchStopped("quota_exhausted", retry_at=error.next_eligible_at) from None
                if isinstance(error, UnknownQuotaLimit):
                    raise DraftResearchStopped("quota_unconfigured") from None
                raise DraftResearchStopped("model_request_failed") from None
        cost = reply.usage.provider_charge_micros
        cost = reply.cost_micros if cost is None else cost
        try:
            result = contract.model_validate(reply.result)
        except ValidationError:
            if not self.settle(reservation_key, cost, [reply.usage]):
                raise DraftResearchStopped("model_outcome_uncertain") from None
            raise DraftResearchStopped("model_request_failed") from None
        if not self.settle(reservation_key, cost, [reply.usage], logical_key=operation,
                           cached=(digest, result.model_dump(mode="json"))):
            raise DraftResearchStopped("model_outcome_uncertain")
        return result

    @staticmethod
    def _lock_account(cursor, account):
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research-quota:{account}",))

    def _mark_uncertain(self, cursor, operation):
        cursor.execute("""
            SELECT id FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
        """, self._identity)
        cursor.execute("""
            UPDATE ar.budget_reservations SET status = 'uncertain'
            WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
                AND status = 'reserved'
        """, (*self._identity, operation))
        cursor.execute("""
            UPDATE ar.provider_quota_operations AS op SET status = 'uncertain', completed_at = clock_timestamp(),
                updated_at = clock_timestamp()
            FROM ar.budget_reservations AS r
            WHERE (r.workspace_id, r.project_id, r.campaign_id, r.operation_key) = (%s, %s, %s, %s)
                AND (op.workspace_id, op.project_id, op.campaign_id, op.reservation_id) =
                    (r.workspace_id, r.project_id, r.campaign_id, r.id)
                AND op.status = 'dispatching'
        """, (*self._identity, operation))

    def _ledger(self, cursor, reservation, operation, entry, reserved, spent, usage, charge_status):
        cursor.execute("""
            INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id,
                entry_key, entry_type, reserved_delta_micros, spent_delta_micros, usage, actual_charge_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        """, (*self._identity, reservation, f"{operation}:{entry}", entry, reserved, spent,
              json.dumps(usage), charge_status))

    def settle(self, operation, cost, usage=(), *, cached=None, release=False, verified=False, uncertain_only=False,
               confirmed_tokens=None, logical_key=None, rate_limit=False, retry_at=None):
        identity = self._identity
        with self._jobs._transaction() as cursor:
            cursor.execute("""
                SELECT id FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
            """, identity)
            if cursor.fetchone() is None:
                return False
            cursor.execute("""
                SELECT op.id, op.provider_account_alias, op.route_id FROM ar.provider_quota_operations AS op
                JOIN ar.budget_reservations AS r ON
                    (op.workspace_id, op.project_id, op.campaign_id, op.reservation_id) =
                    (r.workspace_id, r.project_id, r.campaign_id, r.id)
                WHERE (r.workspace_id, r.project_id, r.campaign_id, r.operation_key) = (%s, %s, %s, %s)
                    AND op.status IN ('dispatching', 'uncertain')
                FOR UPDATE OF op
            """, (*identity, operation))
            provider_operation = cursor.fetchone()
            if provider_operation is not None and not release and not usage and confirmed_tokens is None:
                return False
            if provider_operation is not None:
                self._lock_account(cursor, provider_operation[1])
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
                        reservation_id, request_sha256, value, digest_version)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, 3)
                """, (*identity, logical_key or operation, reservation, cached[0], json.dumps(cached[1])))
            if provider_operation is not None:
                self._settle_provider(cursor, provider_operation, logical_key or operation, usage, evidence, charge, cost,
                                      release, cached is not None, confirmed_tokens, rate_limit, retry_at)
            return True

    def _settle_provider(self, cursor, provider_operation, key, usage, evidence, charge, cost,
                         release, saved, confirmed_tokens, rate_limit=False, retry_at=None):
        operation_id, account, route = provider_operation
        identity = (*self._identity, operation_id)
        tokens = confirmed_tokens if confirmed_tokens is not None else sum(item.total_tokens for item in usage)
        cursor.execute("""
            SELECT dimension, quota_window_id, reserved_units FROM ar.provider_quota_operation_dimensions
            WHERE (workspace_id, project_id, campaign_id, operation_id) = (%s, %s, %s, %s)
            ORDER BY dimension
        """, identity)
        dimensions = cursor.fetchall()
        if not {"requests", "tokens"} <= {row[0] for row in dimensions}:
            raise RuntimeError("A provider operation has incomplete quota receipts.")
        for dimension, window_id, reserved in dimensions:
            actual = settled_units(dimension, tokens)
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units - %s,
                    used_units = used_units + %s, version = version + 1, updated_at = clock_timestamp()
                WHERE id = %s AND reserved_units >= %s
            """, (reserved, actual, window_id, reserved))
            if cursor.rowcount != 1:
                raise RuntimeError("Provider reservation counters no longer cover this operation.")
            cursor.execute("""
                UPDATE ar.provider_quota_operation_dimensions SET used_units = %s, released_units = %s,
                    updated_at = clock_timestamp()
                WHERE (workspace_id, project_id, campaign_id, operation_id, dimension) = (%s, %s, %s, %s, %s)
            """, (actual, max(0, reserved - actual), *identity, dimension))
        request_id = next((item.provider_request_id for item in usage if item.provider_request_id), None)
        metadata = {**evidence, "total_tokens": tokens, "charge_status": charge, "cost_micros": cost,
                    "token_source": "operator" if confirmed_tokens is not None else
                    "provider" if usage and all(item.source == "provider" for item in usage) else
                    "estimate" if usage else "declined"}
        failure = None if saved or release else {"reason": "operator_reconciled" if confirmed_tokens is not None
                                                  else "provider_result_rejected"}
        if rate_limit:
            failure = {"reason": "provider_rate_limit"}
        cursor.execute("""
            UPDATE ar.provider_quota_operations SET status = %s, usage = %s::jsonb, provider_request_id = %s,
                result_key = %s, invalid_result = %s::jsonb, expires_at = %s, completed_at = clock_timestamp(),
                updated_at = clock_timestamp()
            WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
        """, ("released" if release else "settled", json.dumps(metadata), request_id, key if saved else None,
              json.dumps(failure) if failure else None, retry_at, *identity))
        if charge == "confirmed_billed":
            cursor.execute("""
                INSERT INTO ar.provider_route_suspensions (provider_account_alias, route_id)
                VALUES (%s, %s) ON CONFLICT DO NOTHING
            """, (account, route))
