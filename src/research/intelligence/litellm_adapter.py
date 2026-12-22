"""LiteLLM model adapter for the research workflow (Phase 1).

One adapter instance serves exactly one gateway route. It exposes the
same seam as the LangChain and fake adapters in langchain.py:

    plan(objective, baseline) -> ResearchPlan
    run_specialist(task, baseline) -> SpecialistFinding

plus the *_with_usage variants returning a ModelResult. Calls go through
the LiteLLM Python SDK's completion() exactly once per operation: no
Router, no fallbacks, no retries, and no output repair — an invalid
structured response is rejected after its usage has been recorded.
Production calls must go through the ModelGateway (intelligence/
gateway.py); the adapter stays directly usable in tests.

The litellm package is imported lazily, only when a real call is made
or a real support probe runs, so importing this module (or running the
fake-model tests) never requires it. Tests inject completion_fn (and
optionally supports_schema_fn) instead of the real SDK.
"""

import json
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Literal

from pydantic import BaseModel, ValidationError

from ..agents.contracts import BaselineEvidence, ResearchPlan, SpecialistFinding, TaskSpec
from .gateway_errors import ProviderRateLimit
from .langchain import PLAN_MAX_TOKENS, ModelConfigurationError, ModelResult
from .rejected_output_replay import record_rejection
from .prompts import output_messages, plan_messages, specialist_messages
from .usage import UsageLedger, UsageRecord, estimate_tokens


class LiteLLMConfigurationError(ModelConfigurationError):
    """The LiteLLM route cannot be built or may not be dispatched."""


class LiteLLMRequestError(RuntimeError):
    """The provider rejected the request or returned unusable output."""

    def __init__(self, message: str, *, reason: str | None = None):
        super().__init__(message)
        self.reason = reason
        self.json_diagnostic: dict[str, str | int | None] | None = None


class LiteLLMRateLimitError(ProviderRateLimit, LiteLLMRequestError):
    """A provider rate limit (429), carrying the retry hint if given."""


class LiteLLMUncertainError(RuntimeError):
    """The dispatch outcome is unknown; the call must not be resent."""


class ProviderModelMismatch(LiteLLMUncertainError):
    """The provider reported a model outside the route's accepted set."""


@dataclass(frozen=True)
class LiteLLMModelConfig:
    """Explicit configuration for one LiteLLM route.

    ``model`` is the LiteLLM model string (e.g. "openai/gpt-4o-mini");
    ``logical_model_id`` is the id the research contracts use for this
    route (TaskSpec.model_id, and the model_id stamped on usage).
    Secrets are never stored here: only the names of the environment
    variables that hold them.
    """

    route_id: str
    model: str
    logical_model_id: str
    api_key_env: str | None = None
    api_base_env: str | None = None
    temperature: float | None = 0.0
    timeout_seconds: float = 60.0
    accepted_response_models: tuple[str, ...] = ()
    structured_output: Literal["schema", "json", "prompt"] = "schema"

    def __post_init__(self) -> None:
        for name in ("route_id", "model", "logical_model_id"):
            if not getattr(self, name).strip():
                raise LiteLLMConfigurationError(f"LiteLLM config field {name} must be set")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise LiteLLMConfigurationError("LiteLLM timeout_seconds must be positive")
        if self.temperature is not None and not math.isfinite(self.temperature):
            raise LiteLLMConfigurationError("LiteLLM temperature must be finite")
        if self.structured_output not in ("schema", "json", "prompt"):
            raise LiteLLMConfigurationError("invalid LiteLLM structured_output mode")
        object.__setattr__(self, "accepted_response_models",
                           tuple(self.accepted_response_models))

    def accepted_models(self) -> frozenset[str]:
        """Models a response may report for this route: the configured
        model, the bare model name after the first '/' (providers often
        report "gpt-4o-mini" for "openai/gpt-4o-mini"), plus any extras
        the operator explicitly accepted."""
        accepted = {self.model, *self.accepted_response_models}
        if "/" in self.model:
            accepted.add(self.model.split("/", 1)[1])
        return frozenset(accepted)

    def resolve_api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        if self.api_key_env is None:
            return None  # LiteLLM resolves the provider's standard env var
        env = os.environ if environ is None else environ
        key = env.get(self.api_key_env, "").strip()
        if not key:
            raise LiteLLMConfigurationError(
                f"environment variable {self.api_key_env} is not set; "
                f"it must hold the API key for model {self.model!r}")
        return key

    def resolve_api_base(self, environ: Mapping[str, str] | None = None) -> str | None:
        if self.api_base_env is None:
            return None
        env = os.environ if environ is None else environ
        base = env.get(self.api_base_env, "").strip()
        if not base:
            raise LiteLLMConfigurationError(
                f"environment variable {self.api_base_env} is not set; "
                f"it must hold the API base URL for model {self.model!r}")
        return base


def _field(value, *names):
    """First non-None field of a LiteLLM response part, which may be a
    mapping or an object with attributes."""
    if value is None:
        return None
    for name in names:
        if isinstance(value, Mapping):
            if value.get(name) is not None:
                return value[name]
        else:
            attr = getattr(value, name, None)
            if attr is not None:
                return attr
    return None


def _token_count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _cost_micros(cost, source: str) -> int | None:
    """Convert a USD cost to integer micros, rounding up."""
    if cost is None:
        return None
    try:
        amount = Decimal(str(cost))
    except InvalidOperation as error:
        raise LiteLLMRequestError(f"{source} cost is unreadable") from error
    if not amount.is_finite() or amount < 0:
        raise LiteLLMRequestError(f"{source} cost is invalid")
    return int((amount * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


def _retry_hint(error) -> tuple[float | None, datetime | None]:
    """(retry_after_seconds, cooldown_until) parsed from a 429's
    response headers, when the provider sent a usable one."""
    headers = None
    response = getattr(error, "response", None)
    if response is not None:
        headers = getattr(response, "headers", None)
    if headers is None:
        headers = getattr(error, "headers", None)
    values: dict[str, str] = {}
    if isinstance(headers, Mapping):
        values = {str(key).lower(): str(value) for key, value in headers.items()}
    elif headers is not None:
        for key in ("Retry-After", "retry-after-ms"):
            try:
                value = headers.get(key)  # httpx-style case-insensitive map
            except Exception:
                value = None
            if value is not None:
                values[key.lower()] = str(value)
    for attr in ("retry_after", "retry_after_seconds"):
        direct = getattr(error, attr, None)
        if isinstance(direct, (int, float)) and math.isfinite(direct) and direct >= 0:
            return float(direct), None
    raw = values.get("retry-after")
    if raw is None and "retry-after-ms" in values:
        try:
            seconds = float(values["retry-after-ms"]) / 1000.0
            return (seconds if math.isfinite(seconds) and seconds >= 0 else None), None
        except ValueError:
            return None, None
    if raw is None:
        return None, None
    try:
        seconds = float(raw)
        return (seconds if math.isfinite(seconds) and seconds >= 0 else None), None
    except ValueError:
        pass
    try:
        until = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None, None
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    seconds = max(0.0, (until - datetime.now(timezone.utc)).total_seconds())
    return seconds, until


def _map_completion_error(error: Exception) -> Exception:
    """Map a LiteLLM/provider exception onto the adapter's typed errors
    by class name and status code, without importing provider SDKs."""
    name = type(error).__name__.lower().replace("_", "")
    status = None
    for attr in ("status_code", "status"):
        value = getattr(error, attr, None)
        if isinstance(value, int):
            status = value
            break
    message = f"provider returned HTTP {status}" if status is not None else "provider request failed"
    if status == 429 or "ratelimit" in name:
        seconds, until = _retry_hint(error)
        return LiteLLMRateLimitError(message, retry_after_seconds=seconds, cooldown_until=until)
    if (status in (401, 403, 404) or "authentication" in name or "permissiondenied" in name
            or "unauthorized" in name or "notfound" in name):
        return LiteLLMConfigurationError(message)
    if (status in (400, 422) or "badrequest" in name or "invalidrequest" in name
            or "unsupported" in name or "contextwindow" in name or "contentpolicy" in name
            or "unprocessable" in name):
        return LiteLLMRequestError(message)
    # Timeouts, connection failures and anything unrecognised: the
    # request may have reached the provider, so the outcome is
    # uncertain and the gateway must never resend it blindly.
    return LiteLLMUncertainError(message)


class LiteLLMResearchModels:
    """Adapt one LiteLLM route to the research contracts."""

    supports_output_override = True

    def __init__(self, config: LiteLLMModelConfig, *, ledger: UsageLedger | None = None,
                 completion_fn: Callable[..., object] | None = None,
                 supports_schema_fn: Callable[[str], bool] | None = None,
                 environ: Mapping[str, str] | None = None):
        self.config = config
        self.ledger = ledger if ledger is not None else UsageLedger()
        self._completion_fn = completion_fn
        self._supports_schema_fn = supports_schema_fn
        self._environ = environ

    @property
    def structured_output(self) -> str:
        return self.config.structured_output

    # --- dispatch plumbing ------------------------------------------------

    def validate_provider(self) -> None:
        """Check the adapter inputs and SDK capability without submitting a request."""
        self.config.resolve_api_key(self._environ)
        self.config.resolve_api_base(self._environ)
        self._completion()

    def _completion(self) -> Callable[..., object]:
        """Resolve the completion callable, failing closed before any
        dispatch when structured output is not supported for the model.
        With an injected completion_fn and no probe, litellm is never
        imported (the test path)."""
        if self.config.structured_output == "schema" and self._supports_schema_fn is not None:
            try:
                supported = bool(self._supports_schema_fn(self.config.model))
            except Exception as error:
                raise LiteLLMConfigurationError(
                    f"structured-output support probe failed for model "
                    f"{self.config.model!r}") from error
            if not supported:
                raise LiteLLMConfigurationError(
                    f"model {self.config.model!r} does not support structured "
                    "output (response schema); refusing to dispatch")
        if self._completion_fn is not None:
            return self._completion_fn
        try:
            import litellm
        except ImportError as error:
            raise LiteLLMConfigurationError(
                "the 'litellm' package is not installed; it is required "
                "for real provider calls") from error
        if self.config.structured_output == "schema" and self._supports_schema_fn is None:
            probe = getattr(litellm, "supports_response_schema", None)
            if not callable(probe):
                raise LiteLLMConfigurationError("LiteLLM structured-output capability probe is unavailable")
            try:
                supported = bool(probe(model=self.config.model))
            except Exception as error:
                raise LiteLLMConfigurationError(
                    f"structured-output support probe failed for model {self.config.model!r}") from error
            if not supported:
                raise LiteLLMConfigurationError(
                    f"model {self.config.model!r} does not support structured "
                    "output (response schema); refusing to dispatch")
        completion = getattr(litellm, "completion", None)
        if not callable(completion):
            raise LiteLLMConfigurationError("LiteLLM completion is unavailable")
        return completion

    def _record_usage(self, response, kind: str, prompt_text: str, raw_content, finish=None) -> UsageRecord:
        usage = _field(response, "usage")
        prompt = _token_count(_field(usage, "prompt_tokens", "input_tokens"))
        completion = _token_count(_field(usage, "completion_tokens", "output_tokens"))
        source = "provider" if prompt is not None and completion is not None else "estimate"
        if prompt is None:
            prompt = estimate_tokens(prompt_text)
        if completion is None:
            if isinstance(raw_content, BaseModel):
                output_text = raw_content.model_dump_json()
            elif isinstance(raw_content, str):
                output_text = raw_content
            else:
                output_text = json.dumps(raw_content, default=str) if raw_content is not None else ""
            completion = estimate_tokens(output_text)
        prompt_details = _field(usage, "prompt_tokens_details", "prompt_token_details")
        completion_details = _field(usage, "completion_tokens_details", "completion_token_details")
        cached = _field(usage, "cached_prompt_tokens")
        if cached is None:
            cached = _field(prompt_details, "cached_tokens", "cached_prompt_tokens")
        reasoning = _field(usage, "reasoning_tokens")
        if reasoning is None:
            reasoning = _field(completion_details, "reasoning_tokens")
        # SDK response_cost may be computed locally. Keep it separate from
        # a cost explicitly stated in upstream usage.
        cost_error: LiteLLMRequestError | None = None
        provider_charge = sdk_cost = None
        try:
            provider_charge = _cost_micros(_field(usage, "cost"), "provider")
        except LiteLLMRequestError as error:
            cost_error = error
        hidden = _field(response, "_hidden_params", "hidden_params")
        try:
            sdk_cost = _cost_micros(_field(hidden, "response_cost"), "LiteLLM")
        except LiteLLMRequestError as error:
            cost_error = cost_error or error
        record = self.ledger.record(
            kind, self.config.logical_model_id, prompt, completion, source,
            provider_charge_micros=provider_charge,
            route_id=self.config.route_id,
            provider_request_id=_field(response, "id", "request_id"),
            reported_model=_field(response, "model"),
            cached_prompt_tokens=_token_count(cached) or 0,
            reasoning_tokens=_token_count(reasoning) or 0,
            reported_finish_reason=finish if finish in ('stop','length','content_filter','tool_calls','function_call') else None,
            litellm_cost_micros=sdk_cost)
        if cost_error is not None:
            raise cost_error
        return record

    def _complete(self, kind: str, messages: list[dict[str, str]], contract,
                  max_tokens: int | None) -> ModelResult:
        completion = self._completion()
        messages = output_messages(messages, contract, self.config.structured_output)
        kwargs: dict[str, object] = {
            "model": self.config.model,
            "messages": messages,
            "timeout": self.config.timeout_seconds,
            "num_retries": 0,
            "fallbacks": [],
            "caching": False,
            "no-log": True,
            "drop_params": False,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if self.config.temperature is not None:
            kwargs["temperature"] = self.config.temperature
        if self.config.structured_output == "schema":
            kwargs["response_format"] = contract
        elif self.config.structured_output == "json":
            kwargs["response_format"] = {"type": "json_object"}
        api_key = self.config.resolve_api_key(self._environ)
        if api_key is not None:
            kwargs["api_key"] = api_key
        api_base = self.config.resolve_api_base(self._environ)
        if api_base is not None:
            kwargs["api_base"] = api_base
        try:
            response = completion(**kwargs)
        except Exception as error:
            raise _map_completion_error(error) from error

        choices = _field(response, "choices")
        choice = choices[0] if choices else None
        message = _field(choice, "message") or choice
        content = _field(message, "content") if message is not None else None
        # Usage is recorded BEFORE the output is judged: a billable
        # response with unusable output still consumed provider quota.
        usage = self._record_usage(response, kind,
                                   "".join(part["content"] for part in messages), content, _field(choice, "finish_reason"))
        reported = _field(response, "model")
        if reported is not None and reported not in self.config.accepted_models():
            raise ProviderModelMismatch(
                f"provider reported an unapproved model for route {self.config.route_id!r}")
        finish = _field(choice, "finish_reason")
        if finish in ("length", "content_filter"):
            raise LiteLLMRequestError("provider returned truncated or filtered output",
                                      reason="output_truncated" if finish == "length" else "output_filtered")
        if message is not None and (_field(message, "tool_calls", "function_call")
                                    or _field(message, "refusal")):
            raise LiteLLMRequestError(
                "provider returned a tool call or refusal where structured text was required")
        try:
            parsed = self._parse(content, contract)
        except LiteLLMRequestError as error:
            if error.json_diagnostic is not None:
                error.json_diagnostic.update(
                    structured_output=self.config.structured_output,
                    finish_reason=usage.reported_finish_reason,
                )
            record_rejection(content, contract, error, self._parse)
            raise
        return ModelResult(result=parsed, usage=usage)

    @staticmethod
    def _parse(content, contract):
        """Validate the provider's content against the contract. No
        repair: anything that is not the contract itself, a JSON object
        string, or a mapping is rejected."""
        if isinstance(content, contract):
            return content
        data = content
        if isinstance(content, str):
            text = content.strip()
            if not text:
                raise LiteLLMRequestError("provider returned empty content", reason="empty_output")
            try:
                data = json.loads(text)
            except json.JSONDecodeError as error:
                rejection = LiteLLMRequestError(
                    "provider content is not valid JSON", reason="invalid_json")
                rejection.json_diagnostic = {
                    "category": "json_syntax",
                    "position": error.pos,
                    "line": error.lineno,
                    "column": error.colno,
                }
            else:
                rejection = None
            if rejection is not None:
                # JSONDecodeError retains the original provider document.
                raise rejection
        if isinstance(data, Mapping):
            try:
                return contract.model_validate(data)
            except ValidationError as error:
                raise LiteLLMRequestError(
                    f"provider output failed {contract.__name__} validation", reason="invalid_structure") from error
        raise LiteLLMRequestError(
            f"provider content of type {type(content).__name__} is not a structured result")

    # --- the adapter seam ---------------------------------------------------

    def structured_with_usage(self, request) -> ModelResult:
        return self._complete(request.kind, request.messages(), request.structured_contract, request.max_output_tokens)

    def transport_identity(self):
        from ..kernel import fingerprint

        return {
            "adapter": "litellm-research-v1", "endpoint_sha256": fingerprint(self.config.resolve_api_base(self._environ)),
            "temperature": self.config.temperature, "model": self.config.model,
            "accepted_models": sorted(self.config.accepted_models()), "timeout_seconds": self.config.timeout_seconds,
        }

    def plan_with_usage(self, objective: str, baseline: BaselineEvidence, *, max_output_tokens=None) -> ModelResult:
        return self._complete("plan", plan_messages(objective, baseline),
                              ResearchPlan, PLAN_MAX_TOKENS if max_output_tokens is None else max_output_tokens)

    def plan(self, objective: str, baseline: BaselineEvidence) -> ResearchPlan:
        return self.plan_with_usage(objective, baseline).result

    def run_specialist_with_usage(self, task: TaskSpec,
                                  baseline: BaselineEvidence | None, *, max_output_tokens=None) -> ModelResult:
        if task.model_id != self.config.logical_model_id:
            raise LiteLLMConfigurationError(
                f"task model {task.model_id!r} does not match this route's "
                f"logical model {self.config.logical_model_id!r}; refusing to dispatch")
        return self._complete("specialist", specialist_messages(task, baseline),
                              SpecialistFinding,
                              task.spec.max_output_tokens if max_output_tokens is None else max_output_tokens)

    def run_specialist(self, task: TaskSpec, baseline: BaselineEvidence | None) -> SpecialistFinding:
        return self.run_specialist_with_usage(task, baseline).result
