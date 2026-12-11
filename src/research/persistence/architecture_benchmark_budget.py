"""Shared PostgreSQL reservations for one explicitly approved architecture pilot.

All operations lock one scoped pilot row before looking at run or pilot totals.
This adapter never invokes a model, tool, guest or storage API. A fresh ticket
is only a resource reservation; callers still enforce exact route eligibility,
task/evaluator approvals, the returned deadline, and execution-side isolation.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from ..evaluation.architecture_benchmark_budget import (
    Arm, EstimatedLunaPilotPricing, PilotBudgetDenied, PilotDownstreamCapacity, PilotLimits, PilotProtocol, PilotTask, ProviderCeiling,
    _bound, _digest, _identity, _uuid,
)
from ..experiments.research_environment import ResearchResourceBudget
from ..kernel import Scope, fingerprint


@dataclass(frozen=True, slots=True)
class DurableBudgetPermit:
    operation: str
    kind: str
    fresh: bool
    claim_token: UUID | None
    expires_at: datetime
    reserved_tokens: int
    reserved_micros: int


class _PauseAfterCommit(PilotBudgetDenied):
    """The safety pause must commit before notifying the caller."""


def _document(protocol):
    return {
        "workspace_id": str(protocol.workspace_id), "project_id": str(protocol.project_id),
        "signed_plan_sha256": protocol.signed_plan_sha256,
        "retention_evidence_sha256": protocol.retention_evidence_sha256,
        "provider": asdict(protocol.provider), "limits": asdict(protocol.limits),
        "tool_allowlist": sorted(protocol.tool_allowlist), "tasks": [asdict(task) for task in protocol.tasks],
    }


def _decode(raw, scope):
    protocol = PilotProtocol(
        workspace_id=UUID(raw["workspace_id"]), project_id=UUID(raw["project_id"]),
        signed_plan_sha256=raw["signed_plan_sha256"], retention_evidence_sha256=raw["retention_evidence_sha256"],
        provider=(ProviderCeiling if "max_input_tokens" in raw["provider"] else EstimatedLunaPilotPricing)(**raw["provider"]), limits=PilotLimits(**raw["limits"]),
        tool_allowlist=frozenset(raw["tool_allowlist"]), tasks=tuple(
            PilotTask(**(task | {"guest": ResearchResourceBudget(**task["guest"]) if task["guest"] else None}))
            for task in raw["tasks"]
        ),
    )
    if _document(protocol) != raw or (protocol.workspace_id, protocol.project_id) != (scope.workspace_id, scope.project_id):
        raise PilotBudgetDenied("The persisted pilot protocol is outside its exact approved scope")
    return protocol


class BenchmarkBudgetLedger:
    def __init__(self, connect, scope: Scope, pilot_id: UUID):
        if not callable(connect) or type(scope) is not Scope or not all(
            _uuid(value) for value in (scope.workspace_id, scope.project_id, pilot_id)
        ):
            raise ValueError("The benchmark budget requires an exact PostgreSQL project and pilot identity")
        self._connect, self.scope = connect, scope
        self._key = scope.workspace_id, scope.project_id, pilot_id

    @contextmanager
    def _tx(self):
        delayed = None
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_control")
            cursor.execute("SELECT set_config('app.workspace_id',%s,true)", (str(self.scope.workspace_id),))
            try:
                yield cursor
            except _PauseAfterCommit as error:
                # This private exception is used only to persist a newly detected
                # expired operation's uncertainty. Ordinary denials roll back.
                delayed = error
        if delayed is not None:
            raise PilotBudgetDenied(str(delayed)) from None

    def register(self, protocol: PilotProtocol):
        """Freeze only the explicitly approved protocol; do not start any arm."""
        if type(protocol) is not PilotProtocol or (protocol.workspace_id, protocol.project_id) != self._key[:2]:
            raise PilotBudgetDenied("This benchmark was not approved for the authorized project")
        raw = _document(protocol)
        pin = fingerprint(raw)
        with self._tx() as cursor:
            cursor.execute("""
                WITH timer AS (SELECT clock_timestamp() AS started)
                INSERT INTO ar.architecture_pilots
                    (workspace_id,project_id,id,signed_plan_sha256,protocol_sha256,protocol,started_at,deadline)
                SELECT %s,%s,%s,%s,%s,%s::jsonb,started,started+make_interval(secs=>%s) FROM timer
                WHERE EXISTS(SELECT FROM ar.projects WHERE (workspace_id,id)=(%s,%s) AND status='active')
                ON CONFLICT DO NOTHING
            """, (*self._key, protocol.signed_plan_sha256, pin, Jsonb(raw), protocol.limits.pilot_seconds, *self._key[:2]))
            if cursor.rowcount != 1:
                existing, _, _, _ = self._locked(cursor, active=False)
                if _document(existing) != raw:
                    raise PilotBudgetDenied("This pilot identity already pins a different protocol")
                return pin
            for task in protocol.tasks:
                for arm in Arm:
                    cursor.execute("""
                        INSERT INTO ar.architecture_pilot_runs (workspace_id,project_id,pilot_id,task_id,arm)
                        VALUES (%s,%s,%s,%s,%s)
                    """, (*self._key, task.task_id, arm.value))
        return pin

    def _locked(self, cursor, *, active):
        cursor.execute("""
            SELECT pilot.protocol,pilot.protocol_sha256,pilot.deadline,pilot.paused_reason,project.status
            FROM ar.architecture_pilots pilot JOIN ar.projects project
                ON (project.workspace_id,project.id)=(pilot.workspace_id,pilot.project_id)
            WHERE (pilot.workspace_id,pilot.project_id,pilot.id)=(%s,%s,%s) FOR UPDATE OF pilot
        """, self._key)
        found = cursor.fetchone()
        if found is None:
            raise PilotBudgetDenied("No eligible registered pilot in this project (approval may already be used)")
        raw, pin, deadline, pause, project_status = found
        cursor.execute("SELECT clock_timestamp()")
        now = cursor.fetchone()[0]
        if fingerprint(raw) != pin:
            raise PilotBudgetDenied("The persisted pilot protocol does not match its approved pin")
        try:
            protocol = _decode(raw, self.scope)
        except (ValueError, TypeError, KeyError) as error:
            raise PilotBudgetDenied("The persisted pilot protocol failed closed") from error
        if active:
            if pause is not None or now >= deadline or project_status != "active":
                raise PilotBudgetDenied(f"Pilot is not active: {pause or 'deadline_or_project_closed'}")
            cursor.execute("""
                UPDATE ar.architecture_pilot_operations
                SET state='uncertain', finished_at=clock_timestamp()
                WHERE (workspace_id,project_id,pilot_id)=(%s,%s,%s)
                    AND state='pending' AND expires_at<=clock_timestamp()
                RETURNING operation
            """, self._key)
            if cursor.fetchone() is not None:
                self._pause(cursor, "operation_lease_expired")
                raise _PauseAfterCommit("Pilot paused: expired operation retains its full reservation")
        return protocol, now, deadline, pause

    def _pause(self, cursor, reason):
        cursor.execute("""
            UPDATE ar.architecture_pilots SET paused_reason=coalesce(paused_reason,%s)
            WHERE (workspace_id,project_id,id)=(%s,%s,%s)
        """, (reason, *self._key))

    def pause(self):
        with self._tx() as cursor:
            self._locked(cursor, active=False)
            self._pause(cursor, "operator_pause")

    @staticmethod
    def _task(protocol, task_id, arm):
        if not _identity(task_id) or type(arm) is not Arm:
            raise PilotBudgetDenied("Expected a preregistered task and arm")
        task = next((task for task in protocol.tasks if task.task_id == task_id), None)
        if task is None:
            raise PilotBudgetDenied("No preregistered task for this run")
        return task

    def start_run(self, task_id, arm):
        """Start one run before scheduling work so queue delay counts against wall time."""
        with self._tx() as cursor:
            protocol, now, pilot_deadline, _ = self._locked(cursor, active=True)
            self._task(protocol, task_id, arm)
            deadline = min(pilot_deadline, now + timedelta(seconds=protocol.limits.run_seconds))
            cursor.execute("""
                UPDATE ar.architecture_pilot_runs SET started_at=%s,deadline=%s
                WHERE (workspace_id,project_id,pilot_id,task_id,arm)=(%s,%s,%s,%s,%s) AND started_at IS NULL
            """, (now, deadline, *self._key, task_id, arm.value))
            if cursor.rowcount != 1:
                raise PilotBudgetDenied("The approved run is missing or already started; do not replace it")
        return deadline

    def close_run(self, task_id, arm):
        """Closing a run never forgives an outstanding usage or storage reservation."""
        with self._tx() as cursor:
            protocol, _, _, _ = self._locked(cursor, active=False)
            self._task(protocol, task_id, arm)
            cursor.execute("""
                UPDATE ar.architecture_pilot_runs SET closed_at=coalesce(closed_at,clock_timestamp())
                WHERE (workspace_id,project_id,pilot_id,task_id,arm)=(%s,%s,%s,%s,%s) AND started_at IS NOT NULL
            """, (*self._key, task_id, arm.value))
            if cursor.rowcount != 1:
                raise PilotBudgetDenied("The approved arm run has not started")

    def _deadline(self, cursor, task_id, arm, *, now):
        cursor.execute("""
            SELECT deadline,closed_at FROM ar.architecture_pilot_runs
            WHERE (workspace_id,project_id,pilot_id,task_id,arm)=(%s,%s,%s,%s,%s)
        """, (*self._key, task_id, arm.value))
        row = cursor.fetchone()
        if row is None or row[0] is None or now >= row[0] or row[1] is not None:
            raise PilotBudgetDenied("The approved arm run has not started or its deadline/terminal state was reached")
        return row[0]

    def _replay(self, cursor, operation, signature, kind):
        if not _identity(operation):
            raise PilotBudgetDenied("Expected a bounded idempotency identity")
        cursor.execute("""
            SELECT signature,kind,expires_at,reserved_tokens,reserved_micros
            FROM ar.architecture_pilot_operations
            WHERE (workspace_id,project_id,pilot_id,operation)=(%s,%s,%s,%s)
        """, (*self._key, operation))
        saved = cursor.fetchone()
        if saved is None:
            return None
        if saved[:2] != (signature, kind):
            raise PilotBudgetDenied("An operation cannot be replayed with a changed task, arm, route or request")
        return DurableBudgetPermit(operation, kind, False, None, *saved[2:])

    def _usage(self, cursor, task_id=None, arm=None):
        cursor.execute("""
            SELECT count(*) FILTER (WHERE kind='provider'),
                coalesce(sum(coalesce(actual_tokens,reserved_tokens)) FILTER (WHERE kind='provider'),0)::bigint,
                coalesce(sum(coalesce(actual_micros,reserved_micros)) FILTER (WHERE kind='provider'),0)::bigint,
                count(*) FILTER (WHERE kind='tool'), count(*) FILTER (WHERE kind='experiment'),
                count(*) FILTER (WHERE kind='provider' AND state='pending'),
                count(*) FILTER (WHERE kind='experiment' AND state='pending'),
                coalesce(sum(held_storage_bytes),0)::bigint
            FROM ar.architecture_pilot_operations
            WHERE (workspace_id,project_id,pilot_id)=(%s,%s,%s)
                AND (%s::text IS NULL OR (task_id,arm)=(%s,%s))
        """, (*self._key, task_id, task_id, arm.value if arm is not None else None))
        return cursor.fetchone()

    def _insert(self, cursor, task_id, arm, operation, signature, kind, expires_at, *,
                identity=None, tokens=0, cost=0, storage=0, completed=None):
        claim = uuid4()
        cursor.execute("""
            INSERT INTO ar.architecture_pilot_operations (
                workspace_id,project_id,pilot_id,task_id,arm,operation,signature,kind,reasoning_id,claim_token,
                expires_at,state,reserved_tokens,reserved_micros,held_storage_bytes,finished_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (*self._key, task_id, arm.value, operation, signature, kind, identity, claim, expires_at,
              "settled" if completed is not None else "pending", tokens, cost, storage, completed))
        return DurableBudgetPermit(operation, kind, True, claim if completed is None else None, expires_at, tokens, cost)

    def reserve_provider(self, task_id, arm, *, operation, identity, route_sha256, pricing_sha256,
                         context, output_tokens, timeout_seconds=120, downstream_tokens=0, downstream_micros=0,
                         downstream_calls=0, downstream_seconds=0, check_only=False):
        with self._tx() as cursor:
            protocol, now, _, _ = self._locked(cursor, active=True)
            self._task(protocol, task_id, arm)
            caps, pin = protocol.limits, protocol.provider
            if (not _identity(identity) or (route_sha256,pricing_sha256)!=(pin.route_sha256,pin.pricing_sha256)
                    or type(context) is not bytes or not 1 <= len(context) <= caps.context_bytes
                    or not _bound(timeout_seconds, 1, 240)
                    or not _bound(downstream_tokens, 0, caps.tokens_per_run)
                    or not _bound(downstream_micros, 0, caps.spend_per_run_micros)
                    or not _bound(downstream_calls, 0, caps.calls_per_run)
                    or not _bound(downstream_seconds, 0, caps.run_seconds)):
                raise PilotBudgetDenied("The provider, context and timeout must exactly satisfy the approved route")
            signature = fingerprint([task_id, arm.value, identity, route_sha256, pricing_sha256,
                                     sha256(context).hexdigest(), output_tokens, timeout_seconds,
                                     downstream_tokens, downstream_micros, downstream_calls, downstream_seconds])
            if replay := self._replay(cursor, operation, signature, "provider"):
                if check_only:
                    raise PilotBudgetDenied("Previously admitted work is not schedulable again")
                return replay
            deadline = self._deadline(cursor,task_id,arm,now=now)
            expires_at = now + timedelta(seconds=timeout_seconds)
            if expires_at > deadline:
                raise PilotBudgetDenied("The verified provider timeout cannot fit the remaining run deadline")
            tokens, cost = (pin.reserve(output_tokens, context=context)
                            if type(pin) is EstimatedLunaPilotPricing else pin.reserve(output_tokens))
            run, total = self._usage(cursor,task_id,arm), self._usage(cursor)
            if downstream_calls and (expires_at+timedelta(seconds=downstream_seconds) > deadline
                    or run[0]+1+downstream_calls > (1 if arm is Arm.SINGLE else caps.calls_per_run)
                    or run[1]+tokens+downstream_tokens > caps.tokens_per_run
                    or run[2]+cost+downstream_micros > caps.spend_per_run_micros
                    or total[0]+1+downstream_calls > caps.total_calls
                    or total[1]+tokens+downstream_tokens > caps.total_tokens
                    or total[2]+cost+downstream_micros > caps.total_spend_micros):
                if check_only:
                    return dict(fits=False, reason='downstream_reserved', input_bytes=len(context),
                                output_allowance=output_tokens, required_tokens=tokens,
                                remaining_run_tokens=caps.tokens_per_run-run[1], reserved_final_tokens=downstream_tokens,
                                remaining_run_calls=caps.calls_per_run-run[0], reserved_final_calls=downstream_calls,
                                remaining_run_seconds=int((deadline-now).total_seconds()),
                                reserved_final_seconds=downstream_seconds)
                raise PilotDownstreamCapacity('Intermediate request cannot leave the required downstream candidate allowance')
            if (run[0] >= (1 if arm is Arm.SINGLE else caps.calls_per_run) or total[0] >= caps.total_calls
                    or run[1]+tokens > caps.tokens_per_run or total[1]+tokens > caps.total_tokens
                    or run[2]+cost > caps.spend_per_run_micros or total[2]+cost > caps.total_spend_micros
                    or total[5] >= caps.reasoning_slots):
                raise PilotBudgetDenied("A durable call, token, spend, or reasoning-slot ceiling was reached")
            cursor.execute("""
                SELECT EXISTS(SELECT FROM ar.architecture_pilot_operations
                    WHERE (workspace_id,project_id,pilot_id,task_id,arm,reasoning_id)=(%s,%s,%s,%s,%s,%s)
                        AND kind='provider' AND state='pending')
            """, (*self._key, task_id, arm.value, identity))
            if cursor.fetchone()[0]:
                raise PilotBudgetDenied("This reasoning identity already owns a provider lease")
            if check_only:
                return dict(fits=True, input_bytes=len(context), output_allowance=output_tokens,
                            required_tokens=tokens, remaining_run_tokens=caps.tokens_per_run-run[1],
                            reserved_final_tokens=downstream_tokens, remaining_run_calls=caps.calls_per_run-run[0],
                            reserved_final_calls=downstream_calls,
                            remaining_run_seconds=int((deadline-now).total_seconds()),
                            reserved_final_seconds=downstream_seconds)
            return self._insert(cursor, task_id, arm, operation, signature, "provider", expires_at,
                                identity=identity, tokens=tokens, cost=cost)

    def consume_tool(self, task_id, arm, *, operation, tool, input_sha256, workspace_id, project_id):
        with self._tx() as cursor:
            protocol, now, _, _ = self._locked(cursor, active=True)
            self._task(protocol, task_id, arm)
            if (arm is Arm.SINGLE or type(tool) is not str or tool not in protocol.tool_allowlist
                    or not _digest(input_sha256) or (workspace_id,project_id)!=self._key[:2]):
                raise PilotBudgetDenied("The arm has no authorization for this scope-bound read-only tool")
            signature = fingerprint([task_id, arm.value, tool, input_sha256, str(workspace_id),str(project_id)])
            if replay := self._replay(cursor, operation, signature, "tool"):
                return replay
            deadline = self._deadline(cursor,task_id,arm,now=now)
            if (self._usage(cursor,task_id,arm)[3] >= protocol.limits.tools_per_run
                    or self._usage(cursor)[3] >= protocol.limits.total_tools):
                raise PilotBudgetDenied("A durable read-tool ceiling was reached")
            return self._insert(cursor,task_id,arm,operation,signature,"tool",deadline,completed=now)

    def reserve_experiment(self, task_id, arm, *, operation, fixture_sha256, workspace_version_sha256, guest):
        with self._tx() as cursor:
            protocol, now, _, _ = self._locked(cursor, active=True)
            task = self._task(protocol,task_id,arm)
            if (not task.empirical or type(guest) is not ResearchResourceBudget or guest != task.guest
                    or fixture_sha256 != task.fixture_sha256 or not _digest(workspace_version_sha256)):
                raise PilotBudgetDenied("No empirical authorization for this exact task and guest tier")
            signature = fingerprint([task_id,arm.value,fixture_sha256,workspace_version_sha256,asdict(guest)])
            if replay := self._replay(cursor,operation,signature,"experiment"):
                return replay
            deadline = self._deadline(cursor,task_id,arm,now=now)
            # A comparison may boot baseline and candidate consecutively. It
            # holds the single native slot for the complete scoped comparison.
            expires_at = now+timedelta(seconds=2*guest.wall_seconds)
            if expires_at > deadline:
                raise PilotBudgetDenied("The complete guest comparison cannot fit the run deadline")
            run,total = self._usage(cursor,task_id,arm),self._usage(cursor)
            storage = 2*(guest.max_prediction_bytes+guest.max_artifact_bytes)
            caps = protocol.limits
            if (run[4] >= (1 if arm is Arm.SINGLE else caps.attempts_per_run) or total[4] >= caps.total_attempts
                    or total[6] >= caps.guest_slots or total[7]+storage > caps.held_storage_bytes):
                raise PilotBudgetDenied("A durable experiment, native-slot or storage ceiling was reached")
            return self._insert(cursor,task_id,arm,operation,signature,"experiment",expires_at,storage=storage)

    def _finish(self, cursor, operation, claim_token, kind, state, actual_tokens=None, actual_micros=None):
        cursor.execute("""
            UPDATE ar.architecture_pilot_operations SET state=%s,actual_tokens=%s,actual_micros=%s,
                finished_at=clock_timestamp()
            WHERE (workspace_id,project_id,pilot_id,operation)=(%s,%s,%s,%s)
                AND kind=%s AND claim_token=%s AND state='pending'
            RETURNING expires_at,reserved_tokens,reserved_micros
        """, (state,actual_tokens,actual_micros,*self._key,operation,kind,claim_token))
        row = cursor.fetchone()
        if row is None:
            raise PilotBudgetDenied("Missing, expired or already settled operation claim")
        return row

    def _settle(self, operation, claim_token, *, actual_tokens, actual_micros, provider_usage=None):
        if not _identity(operation) or not _uuid(claim_token):
            raise PilotBudgetDenied("An exact operation settlement claim is required")
        with self._tx() as cursor:
            protocol, now, _, _ = self._locked(cursor,active=False)
            if provider_usage is not None:
                prompt, completion, charged = provider_usage
                if all(_bound(value,0,2**52-1) for value in (prompt,completion)) and (
                        charged is None or _bound(charged,0,2**53-1)):
                    pin = protocol.provider
                    actual_tokens = prompt+completion
                    quoted = (pin.quote(prompt, completion) if type(pin) is EstimatedLunaPilotPricing else
                              (prompt*pin.input_micros_per_1k+999)//1000 +
                              (completion*pin.output_micros_per_1k+999)//1000+pin.request_micros)
                    actual_micros = max(quoted, charged or 0)
            uncertain = actual_tokens is None or actual_micros is None
            if not uncertain and not all(_bound(value,0,2**53-1) for value in (actual_tokens,actual_micros)):
                raise PilotBudgetDenied("Expected provider-verified bounded usage")
            expiry, tokens, cost = self._finish(cursor,operation,claim_token,"provider",
                "uncertain" if uncertain else "settled", None if uncertain else actual_tokens,
                None if uncertain else actual_micros)
            if uncertain:
                self._pause(cursor,"provider_usage_uncertain")
            elif now >= expiry:
                self._pause(cursor,"operation_lease_expired")
            elif (actual_tokens > tokens or actual_micros > cost
                  or provider_usage is not None and type(protocol.provider) is ProviderCeiling
                  and (prompt > protocol.provider.max_input_tokens
                      or completion > tokens-protocol.provider.max_input_tokens)):
                # A provider can violate the verified input or output contract
                # even when the sum happens to be below the reserved total.
                self._pause(cursor,"provider_overage")
            return "uncertain" if uncertain else "settled"

    def settle_provider(self, operation, claim_token, *, actual_tokens=None, actual_micros=None):
        return self._settle(operation,claim_token,actual_tokens=actual_tokens,actual_micros=actual_micros)

    def settle_provider_usage(self, operation, claim_token, *, prompt_tokens=None, completion_tokens=None,
                              charged_micros=None):
        """Price trustworthy provider-reported counts at the exact frozen rate."""
        return self._settle(operation,claim_token,actual_tokens=None,actual_micros=None,
                            provider_usage=(prompt_tokens,completion_tokens,charged_micros))

    def settle_experiment(self, operation, claim_token, *, cleanup_confirmed):
        if not _identity(operation) or not _uuid(claim_token):
            raise PilotBudgetDenied("An exact experiment settlement claim is required")
        with self._tx() as cursor:
            _, now, _, _ = self._locked(cursor,active=False)
            confirmed = cleanup_confirmed is True
            expiry, _, _ = self._finish(cursor,operation,claim_token,"experiment","settled" if confirmed else "uncertain")
            if not confirmed or now >= expiry:
                self._pause(cursor,"guest_teardown_unverified" if not confirmed else "operation_lease_expired")
            return "settled" if confirmed else "uncertain"

    def status(self):
        """Return aggregate accounting, never authorization or an unsettled ticket."""
        with self._tx() as cursor:
            _, now, deadline, pause = self._locked(cursor,active=False)
            counted = self._usage(cursor)
            cursor.execute("""
                SELECT count(*),count(*) FILTER (WHERE started_at IS NOT NULL),
                    count(*) FILTER (WHERE closed_at IS NOT NULL)
                FROM ar.architecture_pilot_runs WHERE (workspace_id,project_id,pilot_id)=(%s,%s,%s)
            """,self._key)
            planned, started, closed = cursor.fetchone()
            return dict(zip(("provider_calls","tokens","cost_micros","tools","attempts","active_model_calls",
                             "active_experiments","held_storage_bytes"), counted,strict=True),
                        planned_runs=planned, started_runs=started, closed_runs=closed,
                        paused_reason=pause, deadline=deadline, elapsed=now>=deadline)

