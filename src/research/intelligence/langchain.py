"""Model adapters for the research workflow.

Two adapters expose the same pair of callables the orchestration graph
consumes (see orchestration/research.py):

    plan(objective: str, baseline: BaselineEvidence) -> ResearchPlan
    run_specialist(task: TaskSpec, baseline: BaselineEvidence | None)
        -> SpecialistFinding

- FakeResearchModels: deterministic, no network and no credentials; the
  default for tests.
- LangChainResearchModels: wraps LangChain chat models behind structured
  output. Build real providers with LangChainResearchModels.from_config;
  configuration problems raise ModelConfigurationError and never fall back
  to another model silently.

A third adapter, LiteLLMResearchModels (intelligence/litellm_adapter.py),
exposes the same seam over the LiteLLM SDK, one instance per route.
Prompt text lives in intelligence/prompts.py as provider-neutral
dictionaries, shared by both real adapters so they cannot drift apart.

Every call appends one UsageRecord to the adapter's UsageLedger. The
*_with_usage variants return a ModelResult carrying that record alongside
the contract result, so campaigns can settle budgets per call.

Campaign paths do not call an adapter directly: as_gateway() below wraps
an adapter in the ModelGateway (intelligence/gateway.py), the sole
provider invocation boundary. The adapters stay directly usable in tests.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context

from ..agents.contracts import AgentSpec, BaselineEvidence, ResearchPlan, SpecialistFinding, TaskSpec
from .prompts import plan_messages, specialist_messages
from .usage import UsageCallbackHandler, UsageLedger, UsageRecord, estimate_tokens

PLAN_MAX_TOKENS = 2400


class ModelConfigurationError(ValueError):
    """A real-provider model cannot be built from the given configuration."""


@dataclass(frozen=True)
class ModelResult:
    result: ResearchPlan | SpecialistFinding
    usage: UsageRecord


@dataclass(frozen=True)
class ModelConfig:
    """Explicit configuration for one real-provider chat model."""

    provider: str
    model: str
    api_key_env: str = "MODEL_API_KEY"
    temperature: float = 0.0

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model.strip():
            raise ModelConfigurationError("model provider and model name must both be set")

    def resolve_api_key(self, environ: Mapping[str, str] | None = None) -> str:
        env = os.environ if environ is None else environ
        key = env.get(self.api_key_env, "").strip()
        if not key:
            raise ModelConfigurationError(
                f"environment variable {self.api_key_env} is not set; "
                f"it must hold the API key for provider {self.provider!r}")
        return key


def tracing_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """LangSmith tracing is on only when explicitly requested and keyed.

    Requires LANGCHAIN_TRACING_V2=true plus a LangSmith API key in
    LANGSMITH_API_KEY (or its LANGCHAIN_API_KEY alias). Anything else,
    including a key with no tracing flag, leaves tracing off.
    """
    env = os.environ if environ is None else environ
    if env.get("LANGCHAIN_TRACING_V2", "").strip().lower() != "true":
        return False
    return bool(env.get("LANGSMITH_API_KEY", "").strip() or env.get("LANGCHAIN_API_KEY", "").strip())


def _as_langchain_messages(messages: list[dict[str, str]]) -> list:
    """Convert provider-neutral prompt dicts (intelligence/prompts.py)
    to LangChain message objects, preserving order and content."""
    return [
        SystemMessage(content=message["content"]) if message["role"] == "system"
        else HumanMessage(content=message["content"])
        for message in messages
    ]


def _plan_messages(objective: str, baseline: BaselineEvidence) -> list:
    return _as_langchain_messages(plan_messages(objective, baseline))


def _specialist_messages(task: TaskSpec, baseline: BaselineEvidence | None) -> list:
    return _as_langchain_messages(specialist_messages(task, baseline))


def _counts(handler: UsageCallbackHandler, prompt_text: str, result) -> tuple[int, int, str]:
    if handler.usage_metadata:
        return (int(handler.usage_metadata.get("input_tokens", 0)),
                int(handler.usage_metadata.get("output_tokens", 0)), "provider")
    return estimate_tokens(prompt_text), estimate_tokens(result.model_dump_json()), "estimate"


class LangChainResearchModels:
    """Adapt explicitly approved LangChain chat models to research contracts."""

    supports_output_override = True

    def __init__(self, principal: BaseChatModel, specialists: Mapping[str, BaseChatModel], *,
                 ledger: UsageLedger | None = None, principal_model_id: str = "principal"):
        self._principal = principal.with_structured_output(ResearchPlan)
        self._specialists = {
            model_id: model.with_structured_output(SpecialistFinding)
            for model_id, model in specialists.items()
        }
        self.ledger = ledger if ledger is not None else UsageLedger()
        self._principal_model_id = principal_model_id

    @classmethod
    def from_config(cls, principal: ModelConfig, specialists: Mapping[str, ModelConfig], *,
                    environ: Mapping[str, str] | None = None,
                    ledger: UsageLedger | None = None) -> "LangChainResearchModels":
        """Build real provider models from explicit config; no fallback.

        Raises ModelConfigurationError when a required API key is missing,
        when the `langchain` package (or a provider package) is not
        installed, or when the provider rejects the model name.
        """
        def build(config: ModelConfig) -> BaseChatModel:
            api_key = config.resolve_api_key(environ)
            try:
                from langchain.chat_models import init_chat_model
            except ImportError as error:
                raise ModelConfigurationError(
                    "the 'langchain' package is not installed; it is required "
                    "to build real provider models") from error
            try:
                return init_chat_model(config.model, model_provider=config.provider,
                                       api_key=api_key, temperature=config.temperature)
            except Exception as error:
                raise ModelConfigurationError(
                    f"could not create chat model {config.provider}:{config.model}: {error}") from error

        return cls(build(principal), {model_id: build(config) for model_id, config in specialists.items()},
                   ledger=ledger, principal_model_id=f"{principal.provider}:{principal.model}")

    def _invoke(self, runnable, messages: list, max_tokens: int, handler: UsageCallbackHandler):
        handler.reset()
        with tracing_context(enabled=tracing_enabled()):
            return runnable.invoke(messages, config={"callbacks": [handler]}, max_tokens=max_tokens)

    def plan_with_usage(self, objective: str, baseline: BaselineEvidence, *, max_output_tokens=None) -> ModelResult:
        messages = _plan_messages(objective, baseline)
        handler = UsageCallbackHandler()
        raw = self._invoke(self._principal, messages, PLAN_MAX_TOKENS if max_output_tokens is None else max_output_tokens,
                           handler)
        result = ResearchPlan.model_validate(raw)
        usage = self.ledger.record("plan", self._principal_model_id,
                                   *_counts(handler, "".join(m.content for m in messages), result))
        return ModelResult(result=result, usage=usage)

    def plan(self, objective: str, baseline: BaselineEvidence) -> ResearchPlan:
        return self.plan_with_usage(objective, baseline).result

    def run_specialist_with_usage(self, task: TaskSpec,
                                  baseline: BaselineEvidence | None, *, max_output_tokens=None) -> ModelResult:
        messages = _specialist_messages(task, baseline)
        handler = UsageCallbackHandler()
        cap = task.spec.max_output_tokens if max_output_tokens is None else max_output_tokens
        raw = self._invoke(self._specialists[task.model_id], messages, cap, handler)
        result = SpecialistFinding.model_validate(raw)
        usage = self.ledger.record("specialist", task.model_id,
                                   *_counts(handler, "".join(m.content for m in messages), result))
        return ModelResult(result=result, usage=usage)

    def run_specialist(self, task: TaskSpec, baseline: BaselineEvidence | None) -> SpecialistFinding:
        return self.run_specialist_with_usage(task, baseline).result


def as_gateway(models, routes, quota, *, cards=None, spend_mode: str = "free_only", now_fn=None):
    """Wrap a research-model adapter in the ModelGateway (handbook ch.05).

    The gateway becomes the invocation boundary for this adapter: route
    eligibility, spend policy and quota admission are checked before any
    dispatch, and there is no fallback to calling the adapter around it.
    The adapter itself is unchanged and stays directly usable in tests;
    LangSmith tracing behaviour is untouched (the adapter still applies
    its own tracing_context per call). The gateway shares the adapter's
    UsageLedger, so usage from a failed dispatch remains visible for
    settlement.

    Note: this binds the SAME adapter object to every route, which is
    only correct when that object genuinely serves all of them (the
    fake, or one LangChain adapter holding every specialist model).
    Per-route adapters — the LiteLLM adapter is one instance per route —
    must be bound route-by-route by constructing ModelGateway directly.
    """
    from .gateway import ModelGateway, RouteRegistry

    registry = RouteRegistry(now_fn=now_fn)
    for route in routes:
        registry.register(route)
    return ModelGateway(registry, quota, {route.route_id: models for route in routes},
                        ledger=models.ledger, cards=cards, spend_mode=spend_mode, now_fn=now_fn)


class FakeResearchModels:
    """Deterministic model adapter: no network, no credentials.

    With no explicit outputs, plan() mirrors the public smoke plan (a
    baseline analyst plus a retrieval specialist, both derived from the
    given objective) and run_specialist() returns a baseline summary when
    it received baseline evidence, otherwise the length-normalization
    hypothesis. Pass plan=/findings= to control the outputs in tests;
    findings is either one SpecialistFinding for every task or a mapping
    from task role to that role's finding.
    """

    def __init__(self, plan: ResearchPlan | dict | None = None,
                 findings: SpecialistFinding | dict | Mapping[str, SpecialistFinding | dict] | None = None,
                 *, ledger: UsageLedger | None = None):
        self._plan = ResearchPlan.model_validate(plan) if plan is not None else None
        # A dict with a "summary" key is one finding for every task; any
        # other mapping is keyed by task role.
        if findings is None or isinstance(findings, SpecialistFinding) or (
                isinstance(findings, dict) and "summary" in findings):
            self._finding = SpecialistFinding.model_validate(findings) if findings is not None else None
            self._findings_by_role: dict[str, SpecialistFinding] = {}
        else:
            self._finding = None
            self._findings_by_role = {
                role: SpecialistFinding.model_validate(finding) for role, finding in findings.items()
            }
        self.ledger = ledger if ledger is not None else UsageLedger()

    def _make_plan(self, objective: str) -> ResearchPlan:
        if self._plan is not None:
            return ResearchPlan.model_validate(self._plan.model_dump())
        return ResearchPlan(specialists=[
            AgentSpec(role="Baseline analyst", objective=objective, model_profile="research",
                      tool_names=["get_baseline"], max_tool_calls=1, max_output_tokens=160),
            AgentSpec(role="Retrieval specialist", objective="Propose one BM25 configuration to test.",
                      model_profile="research", max_output_tokens=160),
        ])

    def _make_finding(self, task: TaskSpec, baseline: BaselineEvidence | None) -> SpecialistFinding:
        if task.spec.role in self._findings_by_role:
            return SpecialistFinding.model_validate(self._findings_by_role[task.spec.role].model_dump())
        if self._finding is not None:
            return SpecialistFinding.model_validate(self._finding.model_dump())
        if baseline is not None:
            return SpecialistFinding(
                summary=f"Public development baseline Recall@10 was {baseline.recall_at_10:.3f}.")
        return SpecialistFinding(
            summary="Test whether BM25 length normalization improves candidate retrieval.",
            proposed_config="bm25_length_normalization")

    def plan_with_usage(self, objective: str, baseline: BaselineEvidence) -> ModelResult:
        result = self._make_plan(objective)
        usage = self.ledger.record(
            "plan", "fake", estimate_tokens(objective + baseline.model_dump_json()),
            estimate_tokens(result.model_dump_json()), "estimate")
        return ModelResult(result=result, usage=usage)

    def plan(self, objective: str, baseline: BaselineEvidence) -> ResearchPlan:
        return self.plan_with_usage(objective, baseline).result

    def run_specialist_with_usage(self, task: TaskSpec,
                                  baseline: BaselineEvidence | None) -> ModelResult:
        result = self._make_finding(task, baseline)
        prompt = task.model_dump_json() + (baseline.model_dump_json() if baseline is not None else "")
        usage = self.ledger.record(
            "specialist", "fake", estimate_tokens(prompt),
            estimate_tokens(result.model_dump_json()), "estimate")
        return ModelResult(result=result, usage=usage)

    def run_specialist(self, task: TaskSpec, baseline: BaselineEvidence | None) -> SpecialistFinding:
        return self.run_specialist_with_usage(task, baseline).result
