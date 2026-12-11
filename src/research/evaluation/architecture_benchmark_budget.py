"""Fail-closed offline reference controls for the preregistered four-arm pilot.

This ledger is process-local and is not connected to any provider, queue,
tool, MinIO or guest. Production dispatch requires a transactional adapter
with the same rules; never use these records as live authorization.
"""

from dataclasses import dataclass
from hashlib import sha256
from enum import StrEnum
from math import isfinite
import re
from threading import RLock
from time import monotonic
from uuid import UUID

from ..experiments.research_environment import MIB, ResearchResourceBudget


class PilotBudgetDenied(RuntimeError):
    pass


class PilotDownstreamCapacity(PilotBudgetDenied):
    """An optional stage would consume capacity protected for the final artifact."""


class Arm(StrEnum):
    SINGLE = "A"
    TOOL_AGENT = "B"
    FIXED_AGENTS = "C"
    DYNAMIC = "D"


def _bound(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _digest(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _identity(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}", value) is not None


def _uuid(value):
    return type(value) is UUID and value.int != 0


@dataclass(frozen=True, slots=True)
class PilotLimits:
    # Hard maxima from the conditional approval. A separately approved narrower
    # experiment may decrease ceilings; config cannot silently increase them.
    tokens_per_run: int = 24_000
    calls_per_run: int = 6
    spend_per_run_micros: int = 250_000
    context_bytes: int = 24 * 1024
    tools_per_run: int = 8
    attempts_per_run: int = 2
    run_seconds: int = 900
    pilot_seconds: int = 8 * 3600
    reasoning_slots: int = 2
    guest_slots: int = 1
    total_tokens: int = 1_152_000
    total_calls: int = 288
    total_spend_micros: int = 12_000_000
    total_tools: int = 288
    total_attempts: int = 96
    # Reuse the existing project reservation ceiling; uncertainty never frees it.
    held_storage_bytes: int = 64 * MIB

    def __post_init__(self):
        maximums = 24_000, 6, 250_000, 24*1024, 8, 2, 900, 28_800, 2, 1, 1_152_000, 288, 12_000_000, 288, 96, 64*MIB
        if any(not _bound(getattr(self, key), 1, upper)
               for key, upper in zip(self.__dataclass_fields__, maximums, strict=True)):
            raise ValueError("Pilot resource request exceeds conditionally approved ceilings")


@dataclass(frozen=True, slots=True)
class ProviderCeiling:
    route_sha256: str  # Immutable provider/model snapshot + decoding configuration.
    pricing_sha256: str  # Independently approved verified rate.
    max_input_tokens: int
    input_micros_per_1k: int
    output_micros_per_1k: int
    request_micros: int = 0

    def __post_init__(self):
        rates = (self.input_micros_per_1k, self.output_micros_per_1k, self.request_micros)
        if (not _digest(self.route_sha256) or not _digest(self.pricing_sha256)
                or not _bound(self.max_input_tokens, 1, 200_000)
                or any(not _bound(value, 0, 12_000_000) for value in rates)):
            raise ValueError("An exact verified provider route, input ceiling and price are required")

    def reserve(self, output_tokens):
        if not _bound(output_tokens, 1, 24_000):
            raise PilotBudgetDenied("Output allowance is outside the pilot budget")
        total = self.max_input_tokens + output_tokens
        cost = (self.max_input_tokens * self.input_micros_per_1k + 999) // 1000
        cost += (output_tokens * self.output_micros_per_1k + 999) // 1000
        return total, cost + self.request_micros


@dataclass(frozen=True, slots=True)
class EstimatedLunaPilotPricing:
    """Pilot-only allowance for the existing OpenAI alias, not an API config.

    Estimate from serialized UTF-8 bytes and reserve an additional 512
    for framing. These are intentionally conservative compared to ordinary
    prose tokenization, not a provider guarantee. Only provider-measured
    usage can release a reservation. The rates below are buffered public
    text rates; this policy supports no native tools or paid extras.
    """

    route_sha256: str
    pricing_sha256: str

    def __post_init__(self):
        if not _digest(self.route_sha256) or not _digest(self.pricing_sha256):
            raise ValueError("A fixed Luna invocation and pricing evidence hash are required")

    @staticmethod
    def quote(prompt_tokens, completion_tokens):
        if any(not _bound(n, 0, 2**53-1) for n in (prompt_tokens, completion_tokens)):
            raise PilotBudgetDenied("Malformed token evidence")
        # $0.50 input and $1.00 output per million, with each component
        # rounded upward. Do not use these as an invoice.
        return (prompt_tokens + 1) // 2 + completion_tokens

    def reserve(self, output_tokens, *, context=b"{}"):
        if not _bound(output_tokens, 1, 24_000) or type(context) is not bytes:
            raise PilotBudgetDenied("Output allowance or exact input bytes are outside policy")
        estimate = len(context) + 512
        return estimate + output_tokens, self.quote(estimate, output_tokens)

# These are existing read-only server-owned evidence operations, not a new tool registry.
_SCOPED_TOOLS = frozenset({"get_baseline", "get_experiment_history", "get_evaluation_failures",
                           "search_knowledge", "get_source_excerpt", "search_findings"})


@dataclass(frozen=True, slots=True)
class PilotTask:
    task_id: str
    fixture_sha256: str
    empirical: bool
    guest: ResearchResourceBudget | None = None

    def __post_init__(self):
        if (not _identity(self.task_id) or not _digest(self.fixture_sha256) or type(self.empirical) is not bool
                or self.empirical != (self.guest is not None)):
            raise ValueError("Expected a frozen task and an exact empirical or synthesis resource tier")
        if not self.empirical:
            return
        if type(self.guest) is not ResearchResourceBudget:
            raise ValueError("An empirical task needs a verified v2 resource tier")
        for key, ceiling in (
            ("vcpus", 2), ("memory_bytes", 512*MIB), ("overlay_bytes", 384*MIB), ("wall_seconds", 60),
            ("max_dataset_bytes", 4*MIB), ("max_prediction_bytes", 64*1024),
            ("max_artifact_bytes", 2*MIB), ("max_artifacts", 1), ("max_log_bytes", 32*1024),
        ):
            if getattr(self.guest, key) > ceiling:
                raise ValueError(f"Guest {key} exceeds the frozen pilot ceiling")


@dataclass(frozen=True, slots=True)
class PilotProtocol:
    workspace_id: UUID
    project_id: UUID
    tasks: tuple[PilotTask, ...]
    provider: ProviderCeiling | EstimatedLunaPilotPricing
    signed_plan_sha256: str
    retention_evidence_sha256: str | None
    tool_allowlist: frozenset[str]
    limits: PilotLimits = PilotLimits()

    def __post_init__(self):
        if (not _uuid(self.workspace_id) or not _uuid(self.project_id) or not _digest(self.signed_plan_sha256)
                or type(self.provider) not in (ProviderCeiling, EstimatedLunaPilotPricing) or type(self.limits) is not PilotLimits
                or type(self.tasks) is not tuple or len(self.tasks) != 12 or any(type(t) is not PilotTask for t in self.tasks)
                or len({task.task_id for task in self.tasks}) != 12 or len({task.fixture_sha256 for task in self.tasks}) != 12
                or type(self.tool_allowlist) is not frozenset or not self.tool_allowlist <= _SCOPED_TOOLS
                or (self.retention_evidence_sha256 is not None and not _digest(self.retention_evidence_sha256))):
            raise ValueError("The pilot needs twelve distinct scope-bound frozen tasks and one exact provider")
        if any(task.guest is not None and task.guest.max_artifacts for task in self.tasks):
            if not self.retention_evidence_sha256:
                raise ValueError("Persistent artifact capacity needs separate verified automatic retention")
        # An invalid/too costly route stays blocked before even selecting an arm.
        tokens, spend = self.provider.reserve(1)
        if tokens > min(self.limits.tokens_per_run, self.limits.total_tokens) or spend > min(
                self.limits.spend_per_run_micros, self.limits.total_spend_micros):
            raise ValueError("Even a minimum call cannot fit approved worst-case pricing and tokens")


@dataclass(frozen=True, slots=True)
class BudgetPermit:
    operation: str
    kind: str
    fresh: bool
    reserved_tokens: int = 0
    reserved_micros: int = 0


@dataclass(slots=True)
class _Run:
    deadline: float
    calls: int = 0
    tokens: int = 0
    spend: int = 0
    tools: int = 0
    attempts: int = 0
    closed: bool = False


@dataclass(slots=True)
class _Event:
    run: tuple[str, Arm]
    signature: tuple
    permit: BudgetPermit
    state: str = "outstanding"


class OfflinePilotBudgetLedger:
    """Bookkeeping and validation only, deliberately unusable as a live executor."""

    @staticmethod
    def assert_live_dispatch():
        raise PilotBudgetDenied("Live pilot is blocked without a shared durable budget and verified launch gates")

    def __init__(self, protocol: PilotProtocol, *, clock=monotonic):
        if type(protocol) is not PilotProtocol or not callable(clock):
            raise ValueError("Expected a frozen benchmark protocol and process monotonic clock")
        self.protocol = protocol
        self._clock = clock
        self._last = None
        self._lock = RLock()
        self._deadline = self._now() + protocol.limits.pilot_seconds
        self._tasks = {task.task_id: task for task in protocol.tasks}
        self._runs = {}
        self._events = {}
        self._totals = _Run(self._deadline)
        self._held_bytes = 0
        self._halted = None

    def _now(self):
        value = self._clock()
        if (type(value) not in (int,float) or not isfinite(value) or value < 0
                or self._last is not None and value < self._last):
            raise PilotBudgetDenied("The pilot clock is invalid or regressed")
        self._last = value
        return value

    def _live(self):
        if self._halted is not None:
            raise PilotBudgetDenied(self._halted)
        now = self._now()
        if now >= self._deadline:
            raise PilotBudgetDenied("The eight-hour pilot deadline has elapsed")
        return now

    def _run(self, task_id, arm, *, admission=False):
        if not _identity(task_id) or task_id not in self._tasks or type(arm) is not Arm:
            raise PilotBudgetDenied("No preregistered run for this task and arm")
        key = task_id, arm
        if admission:
            now = self._live()
            state = self._runs.get(key)
            if state is None:
                raise PilotBudgetDenied("Start the exact preregistered run once before reserving work")
            if state.closed or now >= state.deadline:
                raise PilotBudgetDenied("The arm-run deadline or terminal state blocks further work")
        return key

    def start_run(self, task_id, arm):
        with self._lock:
            now = self._live()
            key = self._run(task_id, arm)
            if key in self._runs:
                raise PilotBudgetDenied("A preregistered run cannot be restarted or replaced")
            self._runs[key] = _Run(min(self._deadline, now + self.protocol.limits.run_seconds))

    def close_run(self, task_id, arm):
        with self._lock:
            key = self._run(task_id, arm)
            if key not in self._runs:
                raise PilotBudgetDenied("Unknown run")
            state = self._runs[key]
            if not state.closed:
                state.closed = True
            # Closure never frees outstanding tokens, spend, storage or leases.

    def _replay(self, key, operation, signature):
        if not _identity(operation):
            raise PilotBudgetDenied("A stable bounded operation identity is required")
        known = self._events.get(operation)
        if known is None:
            return None
        if known.run != key or known.signature != signature:
            raise PilotBudgetDenied("A prior operation was replayed with different resources or scope")
        permit = known.permit
        return BudgetPermit(permit.operation, permit.kind, False, permit.reserved_tokens, permit.reserved_micros)

    def _new(self, key, operation, signature, *, tokens=0, cost=0, status="outstanding"):
        result = BudgetPermit(operation, signature[0], True, tokens, cost)
        self._events[operation] = _Event(key, signature, result, status)
        return result

    def reserve_provider(self, task_id, arm, *, operation, identity, route_sha256, pricing_sha256,
                         context, output_tokens):
        with self._lock:
            key = self._run(task_id, arm, admission=True)
            caps, pin = self.protocol.limits, self.protocol.provider
            if (not _identity(identity) or (route_sha256, pricing_sha256) != (pin.route_sha256, pin.pricing_sha256)
                    or type(context) is not bytes or not 1 <= len(context) <= caps.context_bytes):
                raise PilotBudgetDenied("A pinned provider, specialist identity and exact bounded context are required")
            signature = "provider", identity, route_sha256, pricing_sha256, sha256(context).hexdigest(), output_tokens
            if replay := self._replay(key, operation, signature):
                return replay
            tokens, cost = (pin.reserve(output_tokens, context=context)
                            if type(pin) is EstimatedLunaPilotPricing else pin.reserve(output_tokens))
            run, total = self._runs[key], self._totals
            if (run.calls >= (1 if arm is Arm.SINGLE else caps.calls_per_run) or total.calls >= caps.total_calls
                    or run.tokens + tokens > caps.tokens_per_run or total.tokens + tokens > caps.total_tokens
                    or run.spend + cost > caps.spend_per_run_micros or total.spend + cost > caps.total_spend_micros):
                raise PilotBudgetDenied("Call, token or verified spend limit reached")
            active = [e for e in self._events.values() if e.permit.kind == "provider" and e.state == "outstanding"]
            if len(active) >= caps.reasoning_slots or any(e.run == key and e.signature[1] == identity for e in active):
                raise PilotBudgetDenied("No free reasoning slot for this identity")
            run.calls += 1
            total.calls += 1
            run.tokens += tokens
            total.tokens += tokens
            run.spend += cost
            total.spend += cost
            return self._new(key, operation, signature, tokens=tokens, cost=cost)

    def settle_provider(self, operation, *, actual_tokens=None, actual_micros=None):
        with self._lock:
            event = self._events.get(operation)
            if event is None or event.permit.kind != "provider" or event.state != "outstanding":
                raise PilotBudgetDenied("Provider settlement is missing or already final")
            if actual_tokens is None or actual_micros is None:
                event.state = "uncertain"
                self._halted = "Pilot paused: unresolved provider usage retains its full reservation"
                return
            if not _bound(actual_tokens, 0, 2**53-1) or not _bound(actual_micros, 0, 2**53-1):
                raise PilotBudgetDenied("Provider settlement must be verified bounded integer usage")
            event.state = "settled"
            tokens_diff = actual_tokens - event.permit.reserved_tokens
            spend_diff = actual_micros - event.permit.reserved_micros
            for account in (self._runs[event.run], self._totals):
                account.tokens += tokens_diff
                account.spend += spend_diff
            if tokens_diff > 0 or spend_diff > 0:
                self._halted = "Pilot paused: provider exceeded its independently reserved bound"

    def settle_luna_usage(self, operation, usage):
        """Keep uncertain calls charged; account using the existing adapter receipt."""
        from ..intelligence.usage import UsageRecord

        pin = self.protocol.provider
        if type(pin) is not EstimatedLunaPilotPricing:
            raise PilotBudgetDenied("Estimate settlement is restricted to the approved Luna pilot")
        if (type(usage) is not UsageRecord or usage.source != "provider"
                or not usage.provider_request_id or usage.reported_model not in ("gpt-6-luna", "openai/gpt-6-luna")):
            self.settle_provider(operation)
            return
        try:
            cost = pin.quote(usage.prompt_tokens, usage.completion_tokens)
            if usage.provider_charge_micros is not None:
                if not _bound(usage.provider_charge_micros, 0, 2**53-1):
                    raise PilotBudgetDenied("Malformed provider charge")
                cost = max(cost, usage.provider_charge_micros)
        except PilotBudgetDenied:
            self.settle_provider(operation)
            return
        self.settle_provider(operation, actual_tokens=usage.total_tokens, actual_micros=cost)

    def consume_tool(self, task_id, arm, *, operation, tool, input_sha256, workspace_id, project_id):
        with self._lock:
            key = self._run(task_id, arm, admission=True)
            caps = self.protocol.limits
            if (arm is Arm.SINGLE or type(tool) is not str or tool not in self.protocol.tool_allowlist
                    or not _digest(input_sha256)
                    or (workspace_id, project_id) != (self.protocol.workspace_id, self.protocol.project_id)):
                raise PilotBudgetDenied("No scope-bound authorization for this read-only tool")
            signature = "tool", tool, input_sha256, workspace_id, project_id
            if replay := self._replay(key, operation, signature):
                return replay
            run, total = self._runs[key], self._totals
            if run.tools >= caps.tools_per_run or total.tools >= caps.total_tools:
                raise PilotBudgetDenied("Tool request limit reached")
            run.tools += 1
            total.tools += 1
            return self._new(key, operation, signature, status="spent")

    def reserve_experiment(self, task_id, arm, *, operation, fixture_sha256, workspace_version_sha256, guest):
        with self._lock:
            key = self._run(task_id, arm, admission=True)
            task, caps = self._tasks[task_id], self.protocol.limits
            if (not task.empirical or fixture_sha256 != task.fixture_sha256 or guest != task.guest
                    or not _digest(workspace_version_sha256)):
                raise PilotBudgetDenied("No empirical authorization for this exact frozen task and guest tier")
            signature = "experiment", fixture_sha256, workspace_version_sha256, guest
            if replay := self._replay(key, operation, signature):
                return replay
            run, total = self._runs[key], self._totals
            if run.attempts >= (1 if arm is Arm.SINGLE else caps.attempts_per_run) or total.attempts >= caps.total_attempts:
                raise PilotBudgetDenied("Experiment attempt limit reached")
            if sum(e.permit.kind == "experiment" and e.state == "outstanding"
                   for e in self._events.values()) >= caps.guest_slots:
                raise PilotBudgetDenied("No verified free native slot")
            storage = guest.max_prediction_bytes + guest.max_artifact_bytes
            if self._held_bytes + storage > caps.held_storage_bytes:
                raise PilotBudgetDenied("Conservative project storage reservation exhausted")
            self._held_bytes += storage
            run.attempts += 1
            total.attempts += 1
            return self._new(key, operation, signature)

    def finish_experiment(self, operation, *, cleanup_confirmed):
        with self._lock:
            event = self._events.get(operation)
            if event is None or event.permit.kind != "experiment" or event.state != "outstanding":
                raise PilotBudgetDenied("Experiment settlement is missing or already final")
            if cleanup_confirmed is not True:
                self._halted = "Pilot paused: native cleanup was not verified"
                return
            event.state = "settled"
            # Safe local reference never assumes object cleanup follows guest teardown.

    def totals(self):
        with self._lock:
            total = self._totals
            return {"runs": len(self._runs), "calls": total.calls, "tokens": total.tokens, "cost_micros": total.spend,
                    "tools": total.tools, "attempts": total.attempts, "held_storage_bytes": self._held_bytes,
                    "halted": self._halted}

