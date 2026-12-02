"""Model adapters for the research workflow.

Names are loaded lazily so importing this package never requires the
LangChain dependencies; they are only needed when an adapter is used.
"""

__all__ = [
    "FakeResearchModels",
    "LangChainResearchModels",
    "LiteLLMConfigurationError",
    "LiteLLMModelConfig",
    "LiteLLMRateLimitError",
    "LiteLLMRequestError",
    "LiteLLMResearchModels",
    "LiteLLMUncertainError",
    "ModelConfig",
    "ModelConfigurationError",
    "ModelResult",
    "ProviderModelMismatch",
    "UsageCallbackHandler",
    "UsageLedger",
    "UsageRecord",
    "estimate_tokens",
    "tracing_enabled",
]

_USAGE_NAMES = {"UsageCallbackHandler", "UsageLedger", "UsageRecord", "estimate_tokens"}
_ADAPTER_NAMES = {
    "FakeResearchModels", "LangChainResearchModels", "ModelConfig",
    "ModelConfigurationError", "ModelResult", "tracing_enabled",
}
_LITELLM_NAMES = {
    "LiteLLMConfigurationError", "LiteLLMModelConfig", "LiteLLMRateLimitError",
    "LiteLLMRequestError", "LiteLLMResearchModels", "LiteLLMUncertainError",
    "ProviderModelMismatch",
}


def __getattr__(name: str):
    if name in _USAGE_NAMES:
        from . import usage

        return getattr(usage, name)
    if name in _ADAPTER_NAMES:
        from . import langchain

        return getattr(langchain, name)
    if name in _LITELLM_NAMES:
        from . import litellm_adapter

        return getattr(litellm_adapter, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
