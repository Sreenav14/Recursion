"""Versioned rate cards: the only price source for settlement (C-5).

A RateCard is an immutable, versioned set of per-route rates. A route is
one provider/model/feature combination (handbook ch.09 section 3.2):
rates are Decimal micros per 1k tokens, each route carries the interval
it applies to, when it was verified, and the evidence that verification
rests on. An unverified, expired or ambiguous route is denied, never
silently priced at zero.

Charge classes (handbook ch.09 section 3.1):
- ``metered``: usage settles at the quoted rate.
- ``verified_zero``: the route is verified free. Its rates must be
  exactly zero AND it must name its evidence — a zero rate without
  evidence is rejected at construction, because "free" is a claim that
  has to be proven, not a default. Settlement quotes it at exactly 0;
  if a provider nevertheless reports a charge for such a route, the
  campaigns settlement path records the amount and suspends the
  campaign (see campaigns/budget.settle_from_usage).

Money is Decimal only here, at quote time; every value that leaves this
module is integer micros. Quotes round UP per call (conservative: a
fraction of a micro is a whole micro owed), never down.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, Decimal

METERED = "metered"
VERIFIED_ZERO = "verified_zero"
CHARGE_CLASSES = (METERED, VERIFIED_ZERO)


class UnknownRouteError(LookupError):
    """No route on the card prices this usage. Fail closed, never 0."""


class RouteNotActiveError(LookupError):
    """The route exists but is outside its applicability interval."""


def _rate(value: Decimal | int | str, field_name: str) -> Decimal:
    if isinstance(value, float):
        raise TypeError(
            f"{field_name} must be Decimal-exact (Decimal, int or str), not float")
    rate = value if isinstance(value, Decimal) else Decimal(value)
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"{field_name} must be a finite, non-negative rate")
    return rate


@dataclass(frozen=True)
class RouteRate:
    route_id: str
    provider: str
    model: str
    feature: str | None  # usage kind ("plan"/"specialist"); None = any kind
    charge_class: str
    input_micros_per_1k_tokens: Decimal
    output_micros_per_1k_tokens: Decimal
    valid_from: datetime
    valid_to: datetime | None
    verified_at: datetime
    evidence_ref: str
    data_policy_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.route_id or not self.provider or not self.model:
            raise ValueError("route_id, provider and model are required")
        if self.charge_class not in CHARGE_CLASSES:
            raise ValueError(f"unknown charge class {self.charge_class!r}")
        if not self.evidence_ref:
            raise ValueError(
                f"route {self.route_id!r} has no evidence ref: "
                "an unverified route is denied, not priced")
        object.__setattr__(self, "input_micros_per_1k_tokens",
                           _rate(self.input_micros_per_1k_tokens,
                                 "input_micros_per_1k_tokens"))
        object.__setattr__(self, "output_micros_per_1k_tokens",
                           _rate(self.output_micros_per_1k_tokens,
                                 "output_micros_per_1k_tokens"))
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError(f"route {self.route_id!r} has an empty validity interval")
        if self.charge_class == VERIFIED_ZERO and (
                self.input_micros_per_1k_tokens != 0
                or self.output_micros_per_1k_tokens != 0):
            raise ValueError(
                f"verified_zero route {self.route_id!r} must have zero rates; "
                "a non-zero rate makes it a metered route")

    def active_at(self, at: datetime) -> bool:
        return self.valid_from <= at and (self.valid_to is None or at < self.valid_to)


@dataclass(frozen=True)
class RateCard:
    version: str
    routes: tuple[RouteRate, ...]
    currency: str = "USD"

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("a rate card needs a version string")
        seen_ids: set[str] = set()
        seen_keys: set[tuple[str, str | None]] = set()
        for route in self.routes:
            if route.route_id in seen_ids:
                raise ValueError(f"duplicate route_id {route.route_id!r}")
            key = (route.model, route.feature)
            if key in seen_keys:
                raise ValueError(
                    f"ambiguous card: two routes price model {route.model!r} "
                    f"feature {route.feature!r}")
            seen_ids.add(route.route_id)
            seen_keys.add(key)

    def route(self, route_id: str) -> RouteRate:
        for route in self.routes:
            if route.route_id == route_id:
                return route
        raise UnknownRouteError(f"rate card {self.version!r} has no route {route_id!r}")

    def route_for(self, model_id: str, kind: str, *, at: datetime | None = None) -> RouteRate:
        """Resolve one usage record to its route: an exact feature match
        wins over the model's any-feature route; no match is an error."""
        exact = fallback = None
        for route in self.routes:
            if route.model != model_id:
                continue
            if route.feature == kind:
                exact = route
            elif route.feature is None:
                fallback = route
        route = exact or fallback
        if route is None:
            raise UnknownRouteError(
                f"rate card {self.version!r} prices no route for "
                f"model {model_id!r} kind {kind!r}")
        if at is not None and not route.active_at(at):
            raise RouteNotActiveError(
                f"route {route.route_id!r} is not active at {at.isoformat()}")
        return route


def quote(card: RateCard, route_id: str, usage, *, at: datetime | None = None) -> int:
    """Price one usage record (anything with prompt_tokens /
    completion_tokens) in integer micros, rounding UP per call.
    A verified_zero route quotes at exactly 0."""
    route = card.route(route_id)
    if at is not None and not route.active_at(at):
        raise RouteNotActiveError(
            f"route {route_id!r} is not active at {at.isoformat()}")
    if route.charge_class == VERIFIED_ZERO:
        return 0
    exact = (route.input_micros_per_1k_tokens * usage.prompt_tokens
             + route.output_micros_per_1k_tokens * usage.completion_tokens) / 1000
    return int(exact.to_integral_value(rounding=ROUND_CEILING))
