"""Token usage records for model calls.

Every model call appends exactly one UsageRecord to a UsageLedger, and
the campaigns layer settles budgets from these records through the
versioned rate card (campaigns/budget.settle_from_usage) — never from a
caller-supplied amount. Counts come from the provider's response
metadata when it reports them (source="provider"); otherwise they are
the documented estimate from estimate_tokens (source="estimate"), so a
record always exists. provider_charge_micros is what the provider
reported actually charging for the call, when it reports one: on a
verified_zero route any nonzero value is an unexpected charge, which
settlement records and treats as a suspension (handbook ch.09 3.1).
"""

import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from langchain_core.callbacks import BaseCallbackHandler


def estimate_tokens(text: str) -> int:
    """Rough token estimate: one token per four characters, at least one."""
    return max(1, math.ceil(len(text) / 4))


@dataclass(frozen=True)
class UsageRecord:
    kind: str  # "plan" or "specialist"
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    source: str  # "provider" or "estimate"
    provider_charge_micros: int | None = None  # charge the provider reported, if any
    # Provider-call evidence (LiteLLM adapter): the gateway route the call
    # rode, the provider's own request id and reported model, and the
    # cached/reasoning token details when the provider exposes them. The
    # detail counts are breakdowns of the totals above, never additions:
    # total_tokens stays prompt + completion.
    route_id: str | None = None
    provider_request_id: str | None = None
    reported_model: str | None = None
    cached_prompt_tokens: int = 0
    reasoning_tokens: int = 0
    litellm_cost_micros: int | None = None
    reported_finish_reason: str | None = None

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class UsageLedger:
    records: list[UsageRecord] = field(default_factory=list)
    _capture: ContextVar[tuple[list[UsageRecord], ...]] = field(
        default_factory=lambda: ContextVar("model_usage_capture", default=()),
        init=False, repr=False, compare=False,
    )

    @contextmanager
    def capture(self):
        """Collect records from the current dispatch only."""
        records: list[UsageRecord] = []
        token = self._capture.set((*self._capture.get(), records))
        try:
            yield records
        finally:
            self._capture.reset(token)

    def record(self, kind: str, model_id: str, prompt_tokens: int, completion_tokens: int,
               source: str, *, provider_charge_micros: int | None = None,
               route_id: str | None = None, provider_request_id: str | None = None,
               reported_model: str | None = None, cached_prompt_tokens: int = 0,
               reasoning_tokens: int = 0, litellm_cost_micros: int | None = None,
               reported_finish_reason: str | None = None) -> UsageRecord:
        if provider_charge_micros is not None and provider_charge_micros < 0:
            raise ValueError("a provider charge cannot be negative")
        if cached_prompt_tokens < 0:
            raise ValueError("cached prompt tokens cannot be negative")
        if reasoning_tokens < 0:
            raise ValueError("reasoning tokens cannot be negative")
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("token counts cannot be negative")
        entry = UsageRecord(kind=kind, model_id=model_id, prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens, source=source,
                            provider_charge_micros=provider_charge_micros,
                            route_id=route_id, provider_request_id=provider_request_id,
                            reported_model=reported_model,
                            cached_prompt_tokens=cached_prompt_tokens,
                            reasoning_tokens=reasoning_tokens,
                            litellm_cost_micros=litellm_cost_micros, reported_finish_reason=reported_finish_reason)
        return self.append(entry)

    def append(self, entry: UsageRecord) -> UsageRecord:
        self.records.append(entry)
        for captured in self._capture.get():
            captured.append(entry)
        return entry

    @property
    def total_prompt_tokens(self) -> int:
        return sum(entry.prompt_tokens for entry in self.records)

    @property
    def total_completion_tokens(self) -> int:
        return sum(entry.completion_tokens for entry in self.records)

    @property
    def total_tokens(self) -> int:
        return sum(entry.total_tokens for entry in self.records)

    def totals_by_model(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for entry in self.records:
            totals[entry.model_id] = totals.get(entry.model_id, 0) + entry.total_tokens
        return totals


class UsageCallbackHandler(BaseCallbackHandler):
    """Capture the usage_metadata of the most recent chat model response."""

    def __init__(self) -> None:
        self.usage_metadata: dict | None = None

    def reset(self) -> None:
        self.usage_metadata = None

    def on_llm_end(self, response, **kwargs) -> None:
        try:
            message = response.generations[0][0].message
        except (IndexError, AttributeError):
            return
        metadata = getattr(message, "usage_metadata", None)
        if metadata:
            self.usage_metadata = dict(metadata)
