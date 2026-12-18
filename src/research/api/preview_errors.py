"""Translate gateway failures without exposing prompt, response or provider details."""

import logging

from ..intelligence.gateway_errors import (
    OperationMismatchError, OperationUncertainError, PolicyDeniedError, ProviderDispatchError,
    ProviderRateLimit, QuotaExhausted, RejectedModelResponse, RouteIneligibleError,
)
from ..intelligence.litellm_adapter import LiteLLMConfigurationError, LiteLLMRequestError
from ..kernel import Problem


def preview_problem(error, request_id):
    cause = error.__cause__
    reason = error.reason if isinstance(error, RejectedModelResponse) else getattr(cause, "reason", None)
    response_errors = {
        "output_truncated": "The planner reached the preview output limit before finishing.",
        "invalid_json": "The planner returned unreadable JSON.",
        "invalid_structure": "The planner response did not match the required preview fields.",
        "empty_output": "The planner returned an empty preview.",
        "output_filtered": "The provider filtered the preview.",
    }
    if isinstance(error, (QuotaExhausted, ProviderRateLimit)):
        status, code, detail = 429, "RATE_LIMITED", "The planner is rate limited. Wait before requesting another preview."
    elif isinstance(error, OperationMismatchError):
        status, code, detail = 409, "REQUEST_CHANGED", "This request key was already used for a different preview."
    elif isinstance(error, PolicyDeniedError):
        status, code, detail = 403, "DENIED", "The planner could not confirm permission for this request."
    elif isinstance(error, RouteIneligibleError) or isinstance(cause, LiteLLMConfigurationError):
        status, code, detail = 503, "ROUTE_UNAVAILABLE", "The configured planner route is unavailable. Check its configuration."
    elif isinstance(reason, str) and reason in response_errors:
        status, code, detail = 502, reason.upper(), response_errors[reason]
    elif isinstance(cause, LiteLLMRequestError):
        status, code, detail = 502, "REQUEST_REJECTED", "The planner rejected the request or returned an unusable response."
    elif isinstance(error, (OperationUncertainError, ProviderDispatchError)):
        status, code, detail = 503, "UNCERTAIN", "The provider outcome is unknown. A metered request may have incurred a charge."
    else:
        status, code, detail = 503, "UNAVAILABLE", "The planner gateway could not complete the preview."
    fields = []
    if code == "INVALID_STRUCTURE":
        from ..intelligence.rejected_output_replay import diagnostics
        from ..kernel.research_contracts import ObjectiveInterpretation
        fields = diagnostics(cause or error, ObjectiveInterpretation)
        if any(row["field"] == "needs" for row in fields):
            detail = "The planner returned an incomplete or invalid research input list. Your objective was received."
            from pydantic import ValidationError
            from ..kernel.research_contracts import InvestigationNeed
            failure = (cause or error).__cause__
            if isinstance(failure, ValidationError):
                missing = sorted({loc[2] for item in failure.errors(include_input=False, include_context=False)
                                  if item["type"] == "missing" and len(loc := item["loc"]) == 3
                                  and loc[0] == "needs" and loc[2] in InvestigationNeed.model_fields})
                if missing:
                    detail += " Missing fields include " + ", ".join(missing) + "."
                    logging.warning("Objective preview request=%s missing need fields=%s", request_id, missing)
    logging.warning("Objective preview request=%s code=%s gateway=%s cause=%s fields=%s", request_id, code,
                    type(error).__name__, type(cause).__name__, fields)
    return Problem(status, "OBJECTIVE_PREVIEW_" + code, "Preview unavailable",
                   detail + " No automatic retry was made. You can save the objective as pending.")
