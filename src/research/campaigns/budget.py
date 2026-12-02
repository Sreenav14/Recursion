"""Campaign budget ledger (contract C-5, in-memory boundary).

Mirrors reserve_budget / settle_budget over integer USD micros:
reservations are idempotent by operation key while in flight, settling
is idempotent for the same actual, and an overshoot is disclosed as an
``uncertain`` reservation, never hidden. Per C-5: settling a negative
actual is rejected, and an operation key whose reservation was released
or settled can never reserve again.

Settlement has exactly one path: ``settle_from_usage`` derives an
attempt's actual micros from the model usage recorded for it, priced
through the campaign's rate card (intelligence/pricing.py). No caller
supplies an actual amount. Verified-zero usage settles at exactly 0
(the reservation itself is the zero-delta ledger entry at this
in-memory boundary); a provider-reported charge on a verified-zero
route is recorded into spend and then raised as UnexpectedCharge so
the caller can suspend the campaign (handbook ch.09 section 3.1).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from ..intelligence.pricing import METERED, VERIFIED_ZERO, RateCard, quote

if TYPE_CHECKING:  # typing only: pricing/settlement duck-type the records
    from ..intelligence.usage import UsageRecord


ApprovalStatus = Literal["pending", "approved", "denied", "expired"]


@dataclass(frozen=True)
class BudgetApproval:
    id: UUID
    base_limit_micros: int
    proposed_budget_limit_micros: int
    reason: str
    requested_by: str
    action_sha256: str
    expires_at: datetime
    decision: Literal["approved", "denied"] | None = None
    decided_by: str | None = None
    decision_reason: str | None = None

    def status_at(self, now: datetime) -> ApprovalStatus:
        if self.decision is not None:
            return self.decision
        return "expired" if now >= self.expires_at else "pending"


class BudgetDenied(RuntimeError):
    """A reservation would exceed the campaign's budget limit."""


class UnexpectedCharge(RuntimeError):
    """A provider charged for usage on a verified-zero route.

    Raised by settle_from_usage AFTER the amount has been settled into
    the ledger (the spend is real and stays recorded); the caller
    suspends the campaign. Carries the route and the amount.
    """

    def __init__(self, route_id: str, amount_micros: int) -> None:
        super().__init__(
            f"provider charged {amount_micros} micros on verified-zero "
            f"route {route_id!r}")
        self.route_id = route_id
        self.amount_micros = amount_micros


@dataclass
class Reservation:
    id: UUID
    campaign_id: UUID
    operation_key: str
    estimate_micros: int
    actual_micros: int | None = None
    status: str = "reserved"  # reserved | settled | released | uncertain
    overshoot: bool = False
    # Settlement provenance, stamped by settle_from_usage (C-5: the card
    # version is written onto every reservation it settles).
    rate_card_version: str | None = None
    charge_class: str | None = None  # verified_zero | metered


@dataclass
class BudgetLedger:
    limit_micros: int
    reserved_micros: int = 0
    spent_micros: int = 0
    reservations: dict[UUID, Reservation] = field(default_factory=dict)
    _by_key: dict[str, UUID] = field(default_factory=dict)

    def reserve(self, campaign_id: UUID, operation_key: str, estimate: int) -> Reservation:
        existing_id = self._by_key.get(operation_key)
        if existing_id is not None:
            existing = self.reservations[existing_id]
            if existing.status == "reserved":  # in-flight replay: no duplicate debit
                return existing
            raise ValueError(
                f"operation key {operation_key!r} already consumed by a "
                f"{existing.status} reservation")
        if estimate < 0 or self.spent_micros + self.reserved_micros + estimate > self.limit_micros:
            raise BudgetDenied("reservation would exceed the campaign budget")
        reservation = Reservation(uuid4(), campaign_id, operation_key, estimate)
        self.reservations[reservation.id] = reservation
        self._by_key[operation_key] = reservation.id
        self.reserved_micros += estimate
        return reservation

    def settle(self, reservation_id: UUID, actual: int) -> Reservation:
        if actual < 0:
            raise ValueError("actual spend cannot be negative")
        reservation = self.reservations[reservation_id]
        if reservation.status in ("settled", "uncertain") and reservation.actual_micros is not None:
            if reservation.actual_micros != actual:
                raise ValueError("reservation already settled with a different actual")
            return reservation
        if reservation.status not in ("reserved", "uncertain"):
            raise ValueError("only a reserved reservation can settle")
        self.reserved_micros -= reservation.estimate_micros
        self.spent_micros += actual
        reservation.actual_micros = actual
        reservation.overshoot = actual > reservation.estimate_micros
        reservation.status = "uncertain" if reservation.overshoot else "settled"
        return reservation

    def mark_uncertain(self, reservation_id: UUID) -> None:
        """Keep a pre-dispatch estimate reserved until the charge can be resolved."""
        reservation = self.reservations[reservation_id]
        if reservation.status == "reserved":
            reservation.status = "uncertain"

    def release(self, reservation_id: UUID) -> Reservation:
        reservation = self.reservations[reservation_id]
        if reservation.status == "released":
            return reservation
        if reservation.status == "settled":
            raise ValueError("a settled reservation cannot be released")
        if reservation.actual_micros is None:
            self.reserved_micros -= reservation.estimate_micros
        # An uncertain reservation already moved its spend to spent_micros;
        # releasing it records the decision without inventing a refund.
        reservation.status = "released"
        return reservation

    def release_open(self) -> None:
        """Release open reservations while preserving uncertain outcomes."""
        for reservation in list(self.reservations.values()):
            if reservation.status == "reserved":
                self.release(reservation.id)


def settle_from_usage(ledger: BudgetLedger, reservation_id: UUID, card: RateCard,
                      records: Iterable["UsageRecord"], *,
                      at: datetime | None = None) -> Reservation:
    """Settle one reservation from recorded usage — the ONLY settlement
    path (C-5). ``records`` are the usage records of one operation
    (a UsageLedger's slice for one attempt; a whole ledger also works).
    Each record is priced through the card: metered routes at their
    quote (rounded up per call), verified-zero routes at exactly 0.
    A record carrying a ``route_id`` is priced through that exact route;
    a record without one resolves by model + kind as before.
    An unknown or inactive route is an error, raised before any money
    moves — never a silent 0. The settled reservation is stamped with
    the card version and its charge class (verified_zero only when
    every record rode a verified-zero route).

    A nonzero provider-reported charge on a verified-zero route is
    added to the settled amount (the spend is real) and then raised as
    UnexpectedCharge so the caller can suspend the campaign; the
    settlement itself stands.
    """
    total = 0
    classes: set[str] = set()
    unexpected: tuple[str, int] | None = None
    for record in records:
        route_id = getattr(record, "route_id", None)
        if route_id is not None:
            # The record names its exact route: price that route, never a
            # model/kind look-alike (the same model can ride two routes at
            # different prices). An unknown route_id raises here, before
            # any money moves.
            route = card.route(route_id)
            quoted = quote(card, route.route_id, record, at=at)
        else:
            route = card.route_for(record.model_id, record.kind, at=at)
            quoted = quote(card, route.route_id, record, at=at)
        classes.add(route.charge_class)
        if route.charge_class == VERIFIED_ZERO:
            charge = record.provider_charge_micros or 0
            if charge:
                total += charge
                if unexpected is None:
                    unexpected = (route.route_id, charge)
        else:
            total += quoted
    reservation = ledger.settle(reservation_id, total)
    reservation.rate_card_version = card.version
    if classes:
        reservation.charge_class = (
            VERIFIED_ZERO if classes == {VERIFIED_ZERO} else METERED)
    if unexpected is not None:
        raise UnexpectedCharge(unexpected[0], unexpected[1])
    return reservation
