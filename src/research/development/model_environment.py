"""Limit local planner and worker credentials to the configured LiteLLM routes."""

import re

from ..intelligence.model_runtime import build_local_objective_runtime


def selected_model_environment(source):
    """Resolve secrets with the same adapter rules used at dispatch, without calling a model."""
    selected = {}
    for role in ("PLANNER", "RESEARCH", "REASONING"):
        prefix = f"RECURSION_{role}"
        model = source.get(f"{prefix}_MODEL", "").strip()
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*/[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,199}", model):
            raise ValueError(f"Set {prefix}_MODEL to a provider/model identifier.")
        if source.get(f"{prefix}_API_BASE", "").strip():
            raise ValueError(f"{prefix}_API_BASE is unsupported by the direct-only development profile.")
        selected[f"{prefix}_MODEL"] = model
        structured = f"{prefix}_STRUCTURED_OUTPUT"
        if structured in source:
            selected[structured] = source[structured]
    runtime = build_local_objective_runtime(source)
    for route in runtime.config.routes:
        name = route.adapter.api_key_env
        selected[name] = source[name]
    return selected
