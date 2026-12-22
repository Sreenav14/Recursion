"""Gateway outcome types shared by lightweight campaign runtimes."""

from datetime import datetime
from enum import StrEnum


class GatewayError(Exception):
    """Base for every typed gateway refusal or failure."""


class RouteUnknownError(GatewayError):
    """The route_id is not in the registry."""


class RouteIneligibleError(GatewayError):
    """Evidence missing/expired, route suspended, or no adapter bound."""


class PolicyDeniedError(GatewayError):
    """The spend policy refuses this route (e.g. metered under free_only)."""


class ObjectiveBudgetGate(StrEnum):
    UNSPECIFIED = "unspecified"
    AGGREGATE_CALLS = "aggregate_calls"
    AGGREGATE_TOKENS = "aggregate_tokens"
    PROVIDER_INPUT_BOUND = "provider_input_bound"
    SPEND = "spend"
    SPECIALIST_CALLS = "specialist_calls"
    SPECIALIST_TOKENS = "specialist_tokens"
    SPECIALIST_CONTEXT = "specialist_context"
    SPECIALIST_SLOTS = "specialist_slots"
    ROUTE_CONTEXT = "route_context"
    SYNTHESIS_RESERVE = "synthesis_reserve"


class ObjectiveModelBudgetExceeded(PolicyDeniedError):
    """An objective has insufficient approved capacity for another call."""

    def __init__(self, message, *, gate=ObjectiveBudgetGate.UNSPECIFIED, token_reservation=None):
        super().__init__(message)
        self.gate = ObjectiveBudgetGate(gate)
        self.token_reservation = token_reservation


class PricingError(GatewayError):
    """No rate card for the route's version, or the route is unpriced."""


class UnknownQuotaLimit(GatewayError):
    """No configured quota window/limit for the bucket — admission denied.

    An unknown limit never justifies aggressive calls (ch.05), so the
    honest default is to deny until an operator configures the window.
    """


class QuotaExhausted(GatewayError):
    """Quota admission denied; carries when admission may succeed again."""

    def __init__(self, message: str, *, scope_key: str, dimension: str,
                 next_eligible_at: datetime | None) -> None:
        super().__init__(message)
        self.scope_key = scope_key
        self.dimension = dimension
        self.next_eligible_at = next_eligible_at


class ProviderDispatchError(GatewayError):
    """The adapter raised after dispatch; the outcome is uncertain."""


RETRYABLE_RESPONSE_REASONS = frozenset({"output_truncated", "empty_output", "invalid_json", "invalid_structure"})


class RejectedModelResponse(ProviderDispatchError):
    """A recorded response arrived but could not be used."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ProviderRateLimit(ProviderDispatchError):
    """A provider declined dispatch with a retry hint when available."""

    def __init__(self, message: str = "", *, retry_after_seconds: float | None = None,
                 cooldown_until: datetime | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.cooldown_until = cooldown_until


class OperationUncertainError(GatewayError):
    """Replay of an operation whose dispatch outcome is unknown — no resend."""


class OperationMismatchError(GatewayError):
    """A replay key was reused for a different request or route."""


class UnexpectedChargeError(GatewayError):
    """Provider-stated spend contradicted a verified-zero route's approval."""
