"""Select a registered public adapter. Search terms never become URLs."""

import re
from unicodedata import normalize

from . import noaa_monthly_co, noaa_monthly_co2


def public_development_source(plan):
    if (plan is None or not plan.python_evaluation_draft or plan.development_dataset
            or plan.superseded_by_id or getattr(plan, "objective_review_pending", False)):
        return None
    objective = normalize("NFKC", plan.objective).casefold()
    constraints = " ".join([objective, *getattr(plan, "constraints", [])]).casefold()
    if re.search(r"\b(?:offline|local.only|no (?:external|network|downloads?|public)|"
                 r"(?:do not|don't|never) (?:use|fetch|download|retrieve|access) (?:external|public|noaa|data)|"
                 r"(?:synthetic|uploaded|project) (?:data|datasets?) only)\b", constraints):
        return None
    review = getattr(plan, "objective_understanding", None)
    needs = review.interpretation.needs if review else None
    if needs == []:
        return None
    # A forecast and its target must come from the objective. Reviewed needs
    # can supply the station, cadence or provider, never change the target.
    gases = [bool(re.search(pattern, objective)) for pattern in
             (r"\b(?:co2|carbon dioxide)\b", r"\b(?:co|carbon monoxide)\b")]
    if sum(gases) != 1 or not re.search(r"\bforecast(?:s|ing)?\b", objective):
        return None
    adapter = noaa_monthly_co2 if gases[0] else noaa_monthly_co
    if adapter.supports_objective(objective):
        return adapter
    for need in needs or []:
        if not need.required:
            continue
        description = normalize("NFKC", f"{need.resource} {need.purpose}").casefold()
        if re.search(r"\b(?:co|carbon monoxide)\b" if gases[0] else r"\b(?:co2|carbon dioxide)\b", description):
            continue
        if adapter.supports_objective(f"{objective} {description}"):
            return adapter
    return None
