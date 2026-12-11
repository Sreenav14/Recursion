"""Use the existing Recursion model gateway for all intelligence pilot arms."""

from collections import Counter
from hashlib import sha256
import json
from dataclasses import dataclass
from uuid import UUID
from time import monotonic_ns

from pydantic import ValidationError

from ..evaluation.architecture_benchmark_budget import EstimatedLunaPilotPricing, PilotBudgetDenied
from ..intelligence.gateway import GatewayRequest
from ..intelligence.model_runtime import build_local_objective_runtime
from ..intelligence.rejected_output_replay import capture_rejected_response

_MODEL = "openai/gpt-6-luna"
_AUTH = "OPENAI_API_KEY"
# Conservative text-only estimate policy approved for the pilot. These are
# accounting bounds, not assertions about the provider's exact bill.
_PRICING = sha256(b"luna-pilot-v1:text-only:500/1000-micros-per-1k:no-tools:bytes+512").hexdigest()


def _encode(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def _context(request, adapter):
    style = adapter.structured_output
    data = {"messages": request.messages(style)}
    if style == "json":
        data["response_format"] = {"type": "json_object"}
    elif style == "schema":
        data["response_format"] = request.structured_contract.model_json_schema()
    return _encode(data)


def _validation_diagnostics(failure, contract):
    """Only known schema fields and error classes; never record model values."""
    known_fields = contract.model_fields
    error = getattr(getattr(failure, "__cause__", None), "__cause__", None)
    if not isinstance(error, ValidationError):
        return None
    allowed = {"missing", "extra_forbidden", "string_type", "string_too_short",
               "string_too_long", "list_type", "too_long", "literal_error",
               "value_error", "model_type"}
    counts = Counter()
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        location = item["loc"]
        field = ("<root>" if not location else location[0]
                 if isinstance(location[0], str) and location[0] in known_fields else "<other>")
        kind = item["type"] if item["type"] in allowed else "other"
        counts[(field, kind)] += 1
    return [{"field": field, "kind": kind, "count": count}
            for (field, kind), count in sorted(counts.items())]


def existing_luna_runtime(environ):
    for key in ("OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_ORGANIZATION", "OPENAI_PROJECT_ID"):
        if environ.get(key, "").strip():
            raise PilotBudgetDenied("The existing direct OpenAI route changed")
    if not environ.get(_AUTH, "").strip():
        raise PilotBudgetDenied("Existing Luna API key is unavailable")
    runtime = build_local_objective_runtime(environ)
    for adapter in runtime.adapters.values():
        config = adapter.config
        if (config.model != _MODEL or config.api_key_env != _AUTH or config.api_base_env is not None
                or config.structured_output != "prompt" or config.temperature is not None):
            raise PilotBudgetDenied("The existing role configuration no longer matches the pilot")
    return runtime


def budget_pricing(runtime):
    identities = {role: adapter.transport_identity() for role, adapter in runtime.adapters.items()}
    return EstimatedLunaPilotPricing(sha256(_encode(identities)).hexdigest(), _PRICING)


@dataclass
class PilotModelGateway:
    runtime: object
    budget: object
    scope: object
    task: str
    arm: object
    run_id: UUID
    pricing: EstimatedLunaPilotPricing
    config_version: str = 'pilot-v1'
    telemetry: object = None
    _final: tuple | None = None
    replay_store: object = None

    def reserve_final(self, operation, output_tokens, max_input_tokens, identity):
        if (self._final is not None or type(operation) is not str or not operation
                or type(output_tokens) is not int or not 1 <= output_tokens <= 8000
                or type(max_input_tokens) is not int or not 512 <= max_input_tokens <= 10000):
            raise PilotBudgetDenied('Invalid downstream candidate reservation')
        self._final = (operation, output_tokens, max_input_tokens, identity)
        return True

    def _prepare(self, request: GatewayRequest, operation: str, identity: str):
        if type(request) is not GatewayRequest or request.structured_contract is None:
            raise PilotBudgetDenied("All pilot calls must use the existing bounded structured gateway")
        route_id = self.runtime.plan_route_id if request.kind == "plan" else (
            self.runtime.specialist_route_by_logical_model["reasoning"]
        )
        adapter = self.runtime.adapters[route_id]
        context = _context(request, adapter)
        op = str(self.run_id) + ":" + sha256((self.config_version + ':' + operation).encode()).hexdigest()[:48]
        downstream = {}
        if self._final is not None:
            final, output, input_max, final_identity = self._final
            if operation == final:
                if identity != final_identity or request.output_allowance != output or len(context)+512 > input_max:
                    raise PilotBudgetDenied(f'Final request would exceed its reserved input envelope ({len(context)+512}/{input_max})')
            else:
                downstream = dict(downstream_calls=1, downstream_tokens=input_max+output,
                                  downstream_micros=self.pricing.quote(input_max, output),
                                  downstream_seconds=int(adapter.config.timeout_seconds)+65)
        return route_id, context, op, dict(operation=op, identity=identity,
                route_sha256=self.pricing.route_sha256, pricing_sha256=self.pricing.pricing_sha256,
                context=context, output_tokens=request.output_allowance,
                timeout_seconds=int(adapter.config.timeout_seconds)+5, **downstream)

    def check_capacity(self, request: GatewayRequest, operation: str, identity: str):
        _, _, op, params = self._prepare(request, operation, identity)
        outcome = self.budget.reserve_provider(self.task, self.arm, check_only=True, **params)
        if callable(self.telemetry):
            self.telemetry(dict(version=self.config_version, arm=self.arm.value, operation=op,
                stage=operation.rsplit(':', 1)[-1], event='specialist_preflight', **outcome))
        return outcome['fits']

    def __call__(self, request: GatewayRequest, operation: str, identity: str):
        route_id, context, op, params = self._prepare(request, operation, identity)
        claim = None

        def admit(route, card, now, estimate, quote):
            nonlocal claim
            if route.route_id != route_id or route.model != _MODEL or card is not None:
                raise PilotBudgetDenied("Existing Luna invocation differs from the approved pilot")
            permit = self.budget.reserve_provider(self.task, self.arm, **params)
            if not permit.fresh:
                raise PilotBudgetDenied("Existing provider operation cannot be resent")
            claim = permit.claim_token

        failure = None
        started_ns = monotonic_ns()
        rejected = []
        capture = (rejected.append if self.config_version in ("architecture-pilot-v5-execution", "architecture-pilot-v5-evi01", "architecture-pilot-v5-evi03",
                                     "architecture-pilot-v5-eng02", "architecture-pilot-v5-evi02", "architecture-pilot-v5-ret02")
                   and self.replay_store is not None else None)
        with self.runtime.gateway.ledger.capture() as measured, capture_rejected_response(capture):
            try:
                result = self.runtime.gateway.invoke(
                    route_id, request, scope=self.scope,
                    operation_key=op, admit_operation=admit,
                )
            except Exception as error:
                failure = error
                raise
            finally:
                if claim is not None:
                    u = measured[0] if len(measured) == 1 else None
                    if (u is None or u.source != "provider" or not u.provider_request_id
                            or u.reported_model not in ("gpt-6-luna", "openai/gpt-6-luna")):
                        self.budget.settle_provider(op, claim)
                    else:
                        self.budget.settle_provider_usage(op, claim,
                            prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
                            charged_micros=u.provider_charge_micros)
                        retained = False
                        if failure is not None and len(rejected) == 1:
                            try:
                                retained = self.replay_store.write(op, rejected[0])
                            except (OSError, ValueError):
                                # Optional diagnostic storage must not weaken or
                                # interrupt budget settlement and fencing.
                                retained = False
                        if callable(self.telemetry):
                            self.telemetry(dict(version=self.config_version, arm=self.arm.value,
                                operation=op, stage=operation.rsplit(':', 1)[-1], input_bytes=len(context),
                                output_allowance=request.output_allowance, prompt_tokens=u.prompt_tokens,
                                completion_tokens=u.completion_tokens, reasoning_tokens=u.reasoning_tokens,
                                finish_reason=u.reported_finish_reason, failed=bool(failure),
                                **({"role": identity, "elapsed_ms": (monotonic_ns()-started_ns)//1_000_000}
                                   if self.config_version in ("architecture-pilot-v5-evi03", "architecture-pilot-v5-eng02",
                                                              "architecture-pilot-v5-evi02", "architecture-pilot-v5-ret02") else {}),
                                parser_reason=getattr(getattr(failure, '__cause__', None), 'reason', None),
                                **({"validation_diagnostics": _validation_diagnostics(failure, request.structured_contract),
                                    "sanitized_replay_recorded": retained}
                                   if self.config_version in ("architecture-pilot-v5-execution", "architecture-pilot-v5-evi01", "architecture-pilot-v5-evi03",
                                     "architecture-pilot-v5-eng02", "architecture-pilot-v5-evi02", "architecture-pilot-v5-ret02") and failure else {})))
                        if u.prompt_tokens > len(context)+512 or u.completion_tokens > request.output_allowance:
                            self.budget.pause()
        if self.budget.status()['paused_reason']:
            raise PilotBudgetDenied('Measured provider usage did not clear the pilot budget fence')
        return result.result
