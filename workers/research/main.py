"""Run the research workflow.

The default mode is the isolated, deterministic ``research-smoke``.
Set ``RECURSION_MODEL_MODE=litellm`` to run the gateway-backed
``research-live`` command with the non-secret model runtime config named
by ``RECURSION_MODEL_RUNTIME_CONFIG``.
"""

import os

from research.cli import main

if __name__ == "__main__":
    if os.environ.get("RECURSION_MODEL_MODE", "").strip().lower() == "litellm":
        runtime_config = os.environ.get("RECURSION_MODEL_RUNTIME_CONFIG", "").strip()
        if not runtime_config:
            raise SystemExit(
                "RECURSION_MODEL_RUNTIME_CONFIG is not set; refusing to start "
                "the LiteLLM research workflow without a model runtime config."
            )
        main(["research-live", "--config", runtime_config])
    else:
        main(["research-smoke"])
