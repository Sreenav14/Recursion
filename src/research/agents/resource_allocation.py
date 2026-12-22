"""Deterministic, bounded allocation of reasoning-agent resources.

This is planning, not a provider or sandbox authorization. The campaign owner
supplies ceilings; proposed specialist requirements may only reduce them.
"""

from dataclasses import dataclass, fields
import json

_CAPS = (250_000, 64, 3600, 256, 1024**2, 16 * 1024**2)


@dataclass(frozen=True, slots=True)
class AgentResources:
    model_tokens: int
    model_calls: int
    execution_seconds: int
    tool_calls: int
    context_bytes: int
    workspace_bytes: int

    def __post_init__(self):
        for field, cap in zip(fields(self), _CAPS, strict=True):
            value = getattr(self, field.name)
            if type(value) is not int or not 0 <= value <= cap:
                raise ValueError("Agent resource quantity outside the supported bounds")

    def quantities(self):
        return tuple(getattr(self, field.name) for field in fields(self))


@dataclass(frozen=True, slots=True)
class SpecialistRequirement:
    key: str
    priority: int
    minimum: AgentResources
    requested: AgentResources

    def __post_init__(self):
        if not isinstance(self.key, str) or not 1 <= len(self.key) <= 96:
            raise ValueError("Expected a stable specialist identity")
        if type(self.priority) is not int or not 1 <= self.priority <= 10:
            raise ValueError("Expected a bounded specialist priority")
        if (type(self.minimum) is not AgentResources or type(self.requested) is not AgentResources
                or any(a > b for a,b in zip(self.minimum.quantities(), self.requested.quantities(), strict=True))):
            raise ValueError("Specialist minimum exceeds its own requirements")
        if not all((self.minimum.model_tokens, self.minimum.model_calls, self.minimum.context_bytes)):
            raise ValueError("Reasoning requires nonzero model and context budgets")


@dataclass(frozen=True, slots=True)
class AgentAllocation:
    grants: tuple[tuple[str, AgentResources], ...]
    deferred: tuple[str, ...]
    max_active: int


def _weighted_grants(baselines, needs, priorities, remaining):
    values = list(baselines)
    while remaining and any(value < need for value, need in zip(values, needs, strict=True)):
        active = [i for i in range(len(values)) if values[i] < needs[i]]
        total = sum(priorities[i] for i in active)
        awarded = 0
        for i in active:
            extra = min(needs[i] - values[i], remaining * priorities[i] // total)
            values[i] += extra
            awarded += extra
        if not awarded:
            # Stable tie-break, not specialist or thread arrival order.
            for i in sorted(active, key=lambda i: (-priorities[i], i))[:remaining]:
                values[i] += 1
                awarded += 1
        remaining -= awarded
    return values


def allocate_agent_resources(*, campaign, per_agent, already_reserved, max_active, requirements):
    """Allocate active slots and all six cumulative quantities, or defer a specialist.

    Input must be the campaign allowance remaining after any planner/adaptive
    reservations not present in requirements. The caller must revalidate and
    settle exact usage under the campaign lock before any side effect.
    """
    if (any(type(value) is not AgentResources for value in (campaign, per_agent, already_reserved))
            or type(max_active) is not int or not 1 <= max_active <= 8
            or not isinstance(requirements,(tuple,list)) or not 1 <= len(requirements) <= 32
            or any(type(r) is not SpecialistRequirement for r in requirements)
            or len(set(r.key for r in requirements)) != len(requirements)):
        raise ValueError("Invalid approved campaign or specialist budget inputs")
    remaining = [a-b for a,b in zip(campaign.quantities(),already_reserved.quantities(),strict=True)]
    if any(value < 0 for value in remaining):
        raise ValueError("Existing reservations exceed the campaign allowance")

    active, deferred = [], []
    ceilings = per_agent.quantities()
    for spec in sorted(requirements, key=lambda spec: (-spec.priority,spec.key)):
        minimum = spec.minimum.quantities()
        if any(value > cap or value > available
               for value, cap, available in zip(minimum, ceilings, remaining, strict=True)):
            deferred.append(spec.key)
            continue
        active.append(spec)
        remaining = [available-value for value, available in zip(minimum,remaining,strict=True)]

    rows = []
    for i, available in enumerate(remaining):
        rows.append(_weighted_grants([spec.minimum.quantities()[i] for spec in active],
                                    [min(spec.requested.quantities()[i],ceilings[i]) for spec in active],
                                    [spec.priority for spec in active],available))
    grants = tuple((spec.key,AgentResources(*(row[i] for row in rows))) for i,spec in enumerate(active))
    return AgentAllocation(grants,tuple(deferred),min(max_active,len(active)))


class AgentContextTooLarge(ValueError):
    """The final context cannot fit, with no payload content attached."""

    def __init__(self, required_chars, limit_chars):
        super().__init__("Indispensable specialist context exceeds the approved cap")
        self.required_chars = required_chars
        self.limit_chars = limit_chars


def pack_agent_context(payload, *, max_bytes, optional_sequences=("evidence", "earlier_audit"),
                       measure_bytes=None, max_text_chars=None, compact_json=False):
    """Fit an exact UTF-8 structured payload without altering required instructions.

    A supplied trusted measurer can include provider messages and the
    response schema; otherwise count just the structured UTF-8 payload.
    Optional items are removed whole, never truncated mid-citation.
    """
    if (type(max_bytes) is not int or max_bytes <= 0 or not isinstance(payload, dict)
            or (measure_bytes is not None and not callable(measure_bytes))
            or (max_text_chars is not None and (type(max_text_chars) is not int or max_text_chars < 1))):
        raise ValueError("An approved structured context cap is required")
    packed = dict(payload)
    for key in optional_sequences:
        if isinstance(packed.get(key), (tuple, list)):
            packed[key] = list(packed[key])
    text = ""

    def fits():
        nonlocal text
        text = json.dumps(packed, ensure_ascii=False, separators=(",", ":") if compact_json else None)
        raw_size = len(text.encode("utf-8"))
        if raw_size > max_bytes or (max_text_chars is not None and len(text) > max_text_chars):
            return False
        if measure_bytes is None:
            return True
        size = measure_bytes(text)
        if type(size) is not int or size < raw_size:
            raise ValueError("The approved context measurer returned an invalid size")
        return size <= max_bytes
    if fits():
        return packed
    for key in optional_sequences:
        while isinstance(packed.get(key), list) and packed[key]:
            packed[key].pop()
            if fits():
                return packed
    raise AgentContextTooLarge(len(text), max_text_chars)
