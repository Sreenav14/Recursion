"""Model runtime composition: the one place a real provider gateway is
built from operator configuration.

The runtime config is a non-secret JSON document naming approved routes,
their versioned rate cards and their provider quota windows. Secrets are
never in the file: each route's adapter names the environment variable
that holds its provider key, and this module verifies that the named
variable is present (never logging its value) before anything is built.

Composition invariants (TARGET-ARCHITECTURE C-5, handbook ch.05):

- exactly one UsageLedger, shared by every per-route LiteLLM adapter and
  by the ModelGateway, so usage from any dispatch settles in one place;
- one LiteLLMResearchModels per route, bound to that route's model;
- the ModelGateway is the sole invocation boundary — the callables built
  here are the only production path from the research graph to a model;
- loading a runtime makes no provider call.
"""

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..agents.contracts import BaselineEvidence, ResearchScope, TaskSpec
from ..kernel.scope import Scope
from .gateway import (
    SPEND_MODES, CardRegistry, GatewayRequest, GatewayResult, ModelGateway,
    ModelRoute, QuotaWindows, RouteRegistry,
)
from .litellm_adapter import LiteLLMModelConfig, LiteLLMResearchModels
from .pricing import RateCard, RouteRate
from .usage import UsageLedger

FEATURES = ("plan", "specialist")


# --- runtime config (strict fields; rates stay decimal strings) --------------


class _ConfigModel(BaseModel):
    # extra="forbid" gives the strict unknown-field behaviour; strict=True
    # is deliberately NOT used: the kernel Contract's strict mode rejects
    # the JSON string forms this file format mandates for datetimes and
    # decimal rates.
    model_config = ConfigDict(extra="forbid", frozen=True)


def _require_aware(value: datetime | None) -> datetime | None:
    """Config datetimes must be timezone-aware: a naive value would only
    fail later, mid-invoke, as a raw TypeError when compared against the
    aware clock. Reject it at load time instead."""
    if value is not None and value.tzinfo is None:
        raise ValueError("model runtime config datetimes must be timezone-aware")
    return value


class AdapterConfig(_ConfigModel):
    logical_model_id: str
    api_key_env: str | None = None
    api_base_env: str | None = None
    temperature: float | None = 0.0
    timeout_seconds: float = 60.0
    accepted_response_models: list[str] = Field(default_factory=list)
    structured_output: Literal["schema", "json", "prompt"] = "schema"


class RouteConfig(_ConfigModel):
    route_id: str
    provider: str  # operator alias for the provider account bucket
    model: str  # LiteLLM model string
    feature: Literal["plan", "specialist"]
    charge_class: Literal["verified_zero", "metered"]
    rate_card_version: str
    capability_evidence_ref: str
    data_policy_ref: str
    verified_at: datetime
    expires_at: datetime
    adapter: AdapterConfig

    @field_validator("verified_at", "expires_at")
    @classmethod
    def _aware(cls, value):
        return _require_aware(value)


class RateRouteConfig(_ConfigModel):
    route_id: str
    provider: str
    model: str
    feature: str | None = None
    charge_class: Literal["verified_zero", "metered"]
    input_micros_per_1k_tokens: str  # decimal string, never a JSON float
    output_micros_per_1k_tokens: str
    valid_from: datetime
    valid_to: datetime | None = None
    verified_at: datetime
    evidence_ref: str
    data_policy_ref: str | None = None

    @field_validator("valid_from", "valid_to", "verified_at")
    @classmethod
    def _aware(cls, value):
        return _require_aware(value)


class RateCardConfig(_ConfigModel):
    version: str
    routes: list[RateRouteConfig] = Field(default_factory=list)
    currency: str = "USD"


class QuotaWindowConfig(_ConfigModel):
    scope_key: str  # provider alias, matching the route's provider
    dimension: Literal["requests", "tokens", "requests_minute", "requests_day", "tokens_minute", "tokens_day",
                       "concurrency"]
    window_start: datetime
    window_end: datetime
    limit: int | None = None  # None = unknown limit; admission denies

    @field_validator("window_start", "window_end")
    @classmethod
    def _aware(cls, value):
        return _require_aware(value)


class ModelRuntimeConfig(_ConfigModel):
    version: Literal[1]
    spend_mode: Literal["free_only", "free_preferred", "performance"] = "free_only"
    plan_route_id: str
    model_profiles: dict[Literal["research", "reasoning"], str]  # agent profile -> logical model id
    specialist_route_by_logical_model: dict[str, str]  # logical model id -> route_id
    routes: list[RouteConfig]
    rate_cards: list[RateCardConfig] = Field(default_factory=list)
    quota_windows: list[QuotaWindowConfig] = Field(default_factory=list)


def load_model_runtime_config(path: str | Path, *, environ: Mapping[str, str] | None = None) -> ModelRuntimeConfig:
    """Parse and schema-validate a runtime config file (no building)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read model runtime config {path}: {error}") from error
    env = os.environ if environ is None else environ
    if isinstance(raw, dict):
        def model_name(value):
            ref = re.fullmatch(r"\$\{(RECURSION_(?:PLANNER|RESEARCH|REASONING)_MODEL)\}", value) if isinstance(value, str) else None
            if ref is None:
                return value
            name = env.get(ref[1], "").strip()
            if not name:
                raise ValueError(f"Set {ref[1]} to the approved LiteLLM model name.")
            return name

        routes = raw.get("routes")
        if isinstance(routes, list):
            for route in routes:
                if isinstance(route, dict):
                    route["model"] = model_name(route.get("model"))
        cards = raw.get("rate_cards")
        if isinstance(cards, list):
            for card in cards:
                if isinstance(card, dict) and isinstance(card.get("routes"), list):
                    for rate in card["routes"]:
                        if isinstance(rate, dict):
                            rate["model"] = model_name(rate.get("model"))
    try:
        return ModelRuntimeConfig.model_validate(raw)
    except ValidationError as error:
        fields = ", ".join(
            f"{'.'.join(map(str, item['loc'])) or 'config'} ({item['type']})"
            for item in error.errors(include_input=False, include_context=False, include_url=False)
        )
        raise ValueError(f"invalid model runtime config fields: {fields}") from error


# --- composition ---------------------------------------------------------------


def _rate(value: str, route_id: str, field_name: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise ValueError(
            f"rate card route {route_id!r} field {field_name} is not a decimal "
            f"string: {value!r}") from error


def _build_cards(config: ModelRuntimeConfig) -> dict[str, RateCard]:
    cards: dict[str, RateCard] = {}
    for card_config in config.rate_cards:
        if card_config.version in cards:
            raise ValueError(f"duplicate rate card version {card_config.version!r}")
        seen: set[str] = set()
        routes = []
        for rate in card_config.routes:
            if rate.route_id in seen:
                raise ValueError(
                    f"duplicate route_id {rate.route_id!r} on rate card "
                    f"{card_config.version!r}")
            seen.add(rate.route_id)
            routes.append(RouteRate(
                route_id=rate.route_id, provider=rate.provider, model=rate.model,
                feature=rate.feature, charge_class=rate.charge_class,
                input_micros_per_1k_tokens=_rate(
                    rate.input_micros_per_1k_tokens, rate.route_id,
                    "input_micros_per_1k_tokens"),
                output_micros_per_1k_tokens=_rate(
                    rate.output_micros_per_1k_tokens, rate.route_id,
                    "output_micros_per_1k_tokens"),
                valid_from=rate.valid_from, valid_to=rate.valid_to,
                verified_at=rate.verified_at, evidence_ref=rate.evidence_ref,
                data_policy_ref=rate.data_policy_ref))
        cards[card_config.version] = RateCard(
            version=card_config.version, routes=tuple(routes),
            currency=card_config.currency)
    return cards


def _validate_routes(config: ModelRuntimeConfig, cards: dict[str, RateCard]) -> None:
    routes: dict[str, RouteConfig] = {}
    for route in config.routes:
        if route.route_id in routes:
            raise ValueError(f"duplicate route_id {route.route_id!r}")
        routes[route.route_id] = route

    plan_route = routes.get(config.plan_route_id)
    if plan_route is None:
        raise ValueError(f"plan_route_id {config.plan_route_id!r} is not a configured route")
    if plan_route.feature != "plan":
        raise ValueError(
            f"plan route {plan_route.route_id!r} serves feature {plan_route.feature!r}, "
            "not 'plan'")

    for logical_model_id, route_id in config.specialist_route_by_logical_model.items():
        route = routes.get(route_id)
        if route is None:
            raise ValueError(
                f"specialist route {route_id!r} for logical model "
                f"{logical_model_id!r} is not a configured route")
        if route.feature != "specialist":
            raise ValueError(
                f"specialist route {route_id!r} serves feature {route.feature!r}, "
                "not 'specialist'")
        if route.adapter.logical_model_id != logical_model_id:
            raise ValueError(
                f"specialist route {route_id!r} is bound to logical model "
                f"{route.adapter.logical_model_id!r}, but the specialist mapping "
                f"names it for {logical_model_id!r}")

    for profile, logical_model_id in config.model_profiles.items():
        if logical_model_id not in config.specialist_route_by_logical_model:
            raise ValueError(
                f"model profile {profile!r} resolves to logical model "
                f"{logical_model_id!r}, which has no specialist route")

    for route in config.routes:
        card = cards.get(route.rate_card_version)
        if card is None:
            raise ValueError(
                f"route {route.route_id!r} names rate card version "
                f"{route.rate_card_version!r}, which is not configured")
        try:
            card_route = card.route(route.route_id)
        except LookupError as error:
            raise ValueError(
                f"rate card {card.version!r} does not price route "
                f"{route.route_id!r}") from error
        for field_name, route_value, card_value in (
                ("provider", route.provider, card_route.provider),
                ("model", route.model, card_route.model),
                ("feature", route.feature, card_route.feature),
                ("charge_class", route.charge_class, card_route.charge_class)):
            if card_value is not None and card_value != route_value:
                raise ValueError(
                    f"route {route.route_id!r} {field_name} mismatch: route says "
                    f"{route_value!r}, rate card {card.version!r} says {card_value!r}")


def _selected_config(config: ModelRuntimeConfig, env: Mapping[str, str]) -> ModelRuntimeConfig:
    routes = {route.route_id: route for route in config.routes}

    def select(role: str, feature: str, default_route_id: str | None) -> RouteConfig | None:
        prefix = f"RECURSION_{role.upper()}"
        model = env.get(f"{prefix}_MODEL", "").strip()
        provider = env.get(f"{prefix}_PROVIDER", "").strip()
        if not model:
            if provider:
                raise ValueError(f"set {prefix}_MODEL when selecting a provider account")
            return routes.get(default_route_id)
        matches = [
            route for route in config.routes
            if route.feature == feature and route.model == model
            and (not provider or route.provider == provider)
        ]
        if len(matches) != 1:
            raise ValueError(f"{prefix}_MODEL must select exactly one approved {feature} route; "
                             f"found {len(matches)} matches")
        return matches[0]

    plan = select("planner", "plan", config.plan_route_id)
    profiles = {}
    specialists = {}
    for profile in ("research", "reasoning"):
        default = config.specialist_route_by_logical_model.get(config.model_profiles.get(profile))
        route = select(profile, "specialist", default)
        if route is None:
            continue
        logical_id = route.adapter.logical_model_id
        if specialists.get(logical_id, route.route_id) != route.route_id:
            raise ValueError(f"selected specialist routes share logical model {logical_id!r}; "
                             "assign distinct logical model IDs")
        specialists[logical_id] = route.route_id
        profiles[profile] = logical_id
    if not specialists:
        raise ValueError("configure at least one specialist model profile")

    selected_ids = {plan.route_id, *specialists.values()}
    return config.model_copy(update={
        "plan_route_id": plan.route_id,
        "model_profiles": profiles,
        "specialist_route_by_logical_model": specialists,
        "routes": [route for route in config.routes if route.route_id in selected_ids],
    })


@dataclass
class ModelRuntime:
    """A fully composed model gateway plus the graph-facing callables."""

    gateway: ModelGateway
    ledger: UsageLedger
    rate_cards: dict[str, RateCard]
    plan_route_id: str
    model_profiles: dict[str, str]
    specialist_route_by_logical_model: dict[str, str]
    config: ModelRuntimeConfig
    adapters: dict[str, LiteLLMResearchModels] = field(default_factory=dict)
    results: dict[str, GatewayResult] = field(default_factory=dict)
    local_development: bool = False
    _environ: Mapping[str, str] = field(default_factory=dict, repr=False)

    # --- graph callables -------------------------------------------------

    def _scope(self, scope: ResearchScope) -> Scope:
        return Scope(workspace_id=scope.workspace_id, project_id=scope.project_id)

    def plan_callable(self, *, scope: ResearchScope, run_id: UUID):
        """The graph's plan_research callable, routed through the gateway."""
        gateway_scope = self._scope(scope)
        operation_key = f"research:{run_id}:plan"

        def plan(objective: str, baseline: BaselineEvidence):
            result = self.gateway.invoke(
                self.plan_route_id,
                GatewayRequest(kind="plan", objective=objective, baseline=baseline),
                scope=gateway_scope, operation_key=operation_key)
            self.results[operation_key] = result
            return result.result

        return plan

    def specialist_callable(self, *, scope: ResearchScope, run_id: UUID):
        """The graph's run_specialist callable, routed by task.model_id."""
        gateway_scope = self._scope(scope)

        def run_specialist(task: TaskSpec, baseline: BaselineEvidence | None):
            route_id = self.specialist_route_by_logical_model.get(task.model_id)
            if route_id is None:
                raise ValueError(
                    f"no specialist route configured for logical model "
                    f"{task.model_id!r}")
            operation_key = f"research:{run_id}:task:{task.id}"
            result = self.gateway.invoke(
                route_id,
                GatewayRequest(kind="specialist", task=task, baseline=baseline),
                scope=gateway_scope, operation_key=operation_key)
            self.results[operation_key] = result
            return result.result

        return run_specialist

    def gateway_callables(self, *, scope: ResearchScope, run_id: UUID):
        """(plan_research, run_specialist) for build_research_graph."""
        return (self.plan_callable(scope=scope, run_id=run_id),
                self.specialist_callable(scope=scope, run_id=run_id))

    # --- reporting ---------------------------------------------------------

    def validate_provider(self) -> None:
        """Validate selected routes for the one-shot operator commands."""
        for route in self.config.routes:
            if self.config.spend_mode == "free_only" and route.charge_class != "verified_zero":
                raise ValueError(f"selected route {route.route_id!r} is metered under free_only")
            self.adapters[route.route_id].validate_provider()

    def operations_summary(self) -> list[dict]:
        """One entry per settled gateway operation, in invocation order."""
        return [
            {"operation_key": operation_key, "route_id": result.route_id,
             "cost_micros": result.cost_micros,
             "rate_card_version": result.rate_card_version,
             "attempt_no": result.attempt_no}
            for operation_key, result in self.results.items()
        ]

    def usage_summary(self) -> list[dict]:
        """The shared ledger as JSON-ready dicts (never prompts or keys)."""
        return [
            {"kind": record.kind, "model_id": record.model_id,
             "route_id": getattr(record, "route_id", None),
             "provider_request_id": getattr(record, "provider_request_id", None),
             "reported_model": getattr(record, "reported_model", None),
             "prompt_tokens": record.prompt_tokens,
             "completion_tokens": record.completion_tokens,
             "total_tokens": record.total_tokens,
             "source": record.source,
             "provider_charge_micros": record.provider_charge_micros,
             "litellm_cost_micros": record.litellm_cost_micros}
            for record in self.ledger.records
        ]

    def summary(self) -> dict:
        """The model-check view: routes, cards, quota and key presence.

        Key entries are presence booleans keyed by environment variable
        NAME; values are never included.
        """
        return {
            "schema_version": 1,
            "mode": "model_check",
            "spend_mode": self.config.spend_mode,
            "plan_route_id": self.plan_route_id,
            "model_profiles": self.model_profiles,
            "specialist_route_by_logical_model": self.specialist_route_by_logical_model,
            "routes": [
                {"route_id": route.route_id, "provider": route.provider,
                 "model": route.model, "feature": route.feature,
                 "charge_class": route.charge_class,
                 "rate_card_version": route.rate_card_version,
                 "logical_model_id": route.adapter.logical_model_id,
                 "structured_output": route.adapter.structured_output}
                for route in self.config.routes
            ],
            "rate_card_versions": sorted(self.rate_cards),
            "quota_windows": [
                {"scope_key": window.scope_key, "dimension": window.dimension,
                 "limit": window.limit}
                for window in self.config.quota_windows
            ],
            "key_env_present": {
                route.adapter.api_key_env: bool(
                    self._environ.get(route.adapter.api_key_env, "").strip())
                for route in self.config.routes
                if route.adapter.api_key_env is not None
            },
            "api_base_env_present": {
                route.adapter.api_base_env: bool(
                    self._environ.get(route.adapter.api_base_env, "").strip())
                for route in self.config.routes
                if route.adapter.api_base_env is not None
            },
        }


def build_model_runtime(config: ModelRuntimeConfig, *,
                        environ: Mapping[str, str] | None = None,
                        now_fn: Callable[[], datetime] | None = None,
                        completion_fn: Callable | None = None, quota_windows=None,
                        local_development: bool = False) -> ModelRuntime:
    """Compose a runtime from a validated config. Makes no provider call."""
    env: Mapping[str, str] = os.environ if environ is None else environ
    from ..orchestration.objective_plan import objective_interpretation_output_tokens

    objective_interpretation_output_tokens(environ=env)
    if config.spend_mode not in SPEND_MODES:
        raise ValueError(f"spend_mode must be one of {SPEND_MODES}, got {config.spend_mode!r}")
    cards = _build_cards(config)
    if not local_development:
        _validate_routes(config, cards)
        config = _selected_config(config, env)

    for route in config.routes:
        for env_name in (route.adapter.api_key_env, route.adapter.api_base_env):
            if env_name is not None and not env.get(env_name, "").strip():
                raise ValueError(
                    f"environment variable {env_name} is not set for route {route.route_id!r}")

    ledger = UsageLedger()
    registry = RouteRegistry(now_fn=now_fn)
    for route in config.routes:
        registry.register(ModelRoute(
            route_id=route.route_id, provider=route.provider, model=route.model,
            feature=route.feature, charge_class=route.charge_class,
            rate_card_version=route.rate_card_version,
            capability_evidence_ref=route.capability_evidence_ref,
            data_policy_ref=route.data_policy_ref,
            verified_at=route.verified_at, expires_at=route.expires_at))

    quota = quota_windows if quota_windows is not None else QuotaWindows()
    if quota_windows is None and any(window.dimension not in ("requests", "tokens") for window in config.quota_windows):
        raise ValueError("Supplemental provider quota windows require durable operation admission.")
    for window in config.quota_windows:
        quota.open_window(window.scope_key, window.dimension, window.window_start,
                          window.window_end, window.limit)

    # A runtime whose quota windows do not cover now can never dispatch;
    # model-check exists to catch exactly that before a live run does.
    now = now_fn() if now_fn is not None else datetime.now(timezone.utc)
    for route in (() if local_development else config.routes):
        rate = cards[route.rate_card_version].route(route.route_id)
        if not rate.active_at(now) or rate.verified_at > now:
            raise ValueError(f"rate card {route.rate_card_version!r} is not active for "
                             f"route {route.route_id!r}")
    for provider in sorted({route.provider for route in config.routes} if not local_development else set()):
        dimensions = {"requests", "tokens"} | {window.dimension for window in config.quota_windows
                                                  if window.scope_key == provider}
        for dimension in sorted(dimensions):
            if not any(window.window_start <= now < window.window_end
                       for window in quota.windows(provider, dimension)):
                raise ValueError(
                    f"no {dimension} quota window covers {now.isoformat()} for "
                    f"provider {provider!r}; add a window covering the run time")

    adapters = {
        route.route_id: LiteLLMResearchModels(
            LiteLLMModelConfig(
                route_id=route.route_id, model=route.model,
                logical_model_id=route.adapter.logical_model_id,
                api_key_env=route.adapter.api_key_env,
                api_base_env=route.adapter.api_base_env,
                temperature=route.adapter.temperature,
                timeout_seconds=route.adapter.timeout_seconds,
                accepted_response_models=tuple(route.adapter.accepted_response_models),
                structured_output=route.adapter.structured_output),
            ledger=ledger, completion_fn=completion_fn, environ=env)
        for route in config.routes
    }

    gateway = ModelGateway(registry, quota, adapters, ledger=ledger,
                           cards=CardRegistry(cards), spend_mode=config.spend_mode,
                           now_fn=now_fn, local_development=local_development)
    return ModelRuntime(
        gateway=gateway, ledger=ledger, rate_cards=cards,
        plan_route_id=config.plan_route_id,
        model_profiles=dict(config.model_profiles),
        specialist_route_by_logical_model=dict(config.specialist_route_by_logical_model),
        config=config, adapters=adapters, local_development=local_development, _environ=env)


def automatic_python_model_pin(runtime, *, accept_metered_usage=False):
    """Pin distinct consent modes so a zero-cost approval cannot authorize charges."""
    if runtime is None or not runtime.local_development:
        return None
    routes = runtime.config.routes
    classes = {route.charge_class for route in routes}
    if not classes or not classes <= {"verified_zero", "metered"}:
        return None
    if accept_metered_usage is not ("metered" in classes):
        return None
    from ..kernel import fingerprint

    runtime_sha = fingerprint(runtime.config.model_dump(mode="json"))
    if accept_metered_usage:
        return fingerprint({"type": "python-plan-metered-consent-v1", "runtime_sha256": runtime_sha})
    return runtime_sha


def build_local_objective_runtime(environ: Mapping[str, str], *, completion_fn=None) -> ModelRuntime:
    """Build exact dotenv routes for the explicitly enabled local objective worker."""
    from datetime import timedelta

    routes = []
    for role in ("planner", "research", "reasoning"):
        prefix = f"RECURSION_{role.upper()}"
        model = environ.get(f"{prefix}_MODEL", "").strip()
        if "/" not in model:
            raise ValueError(f"Set {prefix}_MODEL to an exact provider/model name.")
        provider = model.split("/", 1)[0]
        provider_key = {"azure": "AZURE_API_KEY", "gemini": "GEMINI_API_KEY",
                        "vertex_ai": "VERTEXAI_API_KEY"}.get(provider, f"{provider.upper()}_API_KEY")
        key = next((key for key in (f"{prefix}_API_KEY", provider_key) if environ.get(key, "").strip()), None)
        if key is None:
            raise ValueError(f"Set {provider_key} or {prefix}_API_KEY for the configured model.")
        adapter = AdapterConfig(logical_model_id=role, api_key_env=key, temperature=None,
            api_base_env=f"{prefix}_API_BASE" if environ.get(f"{prefix}_API_BASE", "").strip() else None,
            structured_output=environ.get(f"{prefix}_STRUCTURED_OUTPUT", "prompt"))
        # Stable configuration across separate API and worker starts. These timestamps
        # scope a development identity and do not represent a verified price.
        start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        routes.append(RouteConfig(route_id=f"local-dev:{role}", provider=provider, model=model,
            feature="plan" if role == "planner" else "specialist", charge_class="metered",
            rate_card_version="local-dev-unpriced", capability_evidence_ref="local-operator-opt-in",
            data_policy_ref="local-objective-consent", verified_at=start, expires_at=start + timedelta(days=36525),
            adapter=adapter))
    config = ModelRuntimeConfig(version=1, spend_mode="performance", plan_route_id="local-dev:planner",
        model_profiles={"research": "research", "reasoning": "reasoning"},
        specialist_route_by_logical_model={role: f"local-dev:{role}" for role in ("research", "reasoning")},
        routes=routes)
    return build_model_runtime(config, environ=environ, local_development=True, completion_fn=completion_fn)


def load_model_runtime(path: str | Path, *,
                       environ: Mapping[str, str] | None = None,
                       now_fn: Callable[[], datetime] | None = None,
                       completion_fn: Callable | None = None) -> ModelRuntime:
    """Load a runtime config file and compose its gateway (no provider call)."""
    return build_model_runtime(load_model_runtime_config(path), environ=environ,
                               now_fn=now_fn, completion_fn=completion_fn)
