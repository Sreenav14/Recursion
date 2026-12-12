"""Select a registered public adapter. Search terms never become URLs."""

import re
from unicodedata import normalize

from ..knowledge.requirement_evidence import public_lookup_restricted
from . import movie_ranking, noaa_monthly_co, noaa_monthly_co2
from .movie_ranking import SyntheticMovies as SyntheticMovies

# Only installed adapters can supply a destination, authorization rule and parser.
SOURCES = (noaa_monthly_co, noaa_monthly_co2, movie_ranking, SyntheticMovies)


def registered_source(reference):
    return next(source for source in SOURCES if source.SOURCE == reference)


def source_allowed(source, scope):
    import os
    from urllib.parse import urlsplit

    if source not in SOURCES:
        return False
    if source.ORIGIN == "synthetic":
        return True
    if source.WORKSPACE_SETTING:
        return os.environ.get(source.WORKSPACE_SETTING) == str(scope.workspace_id)
    return urlsplit(source.SOURCE).hostname in os.environ.get("RECURSION_DATASET_PUBLIC_HOSTS", "").split(",")


def eligible(plan):
    if (plan is None or not plan.python_evaluation_draft or plan.development_dataset
            or plan.superseded_by_id or getattr(plan, "objective_review_pending", False)):
        return False
    review = getattr(plan, "objective_understanding", None)
    return not review or review.interpretation.needs != []


def requested_project_names(plan):
    """A user-supplied reference, never a planner-selected cross-project ID."""
    if not eligible(plan):
        return None
    review = getattr(plan, "objective_understanding", None)
    names = []
    for instruction in (plan.objective, *getattr(plan, "external_references", ()),
                        *getattr(plan, "constraints", ()),
                        *(answer.answer for answer in getattr(review, "clarification_answers", ()))):
        if instruction.strip().casefold().startswith("dataset:"):
            names.append(instruction.partition(":")[2].strip())
        elif re.search(r"\bproject\s+dataset\b", instruction, re.I):
            # An excluded, incomplete or ambiguous local reference must never
            # trigger a guessed attachment or fall through to a download.
            if re.search(r"\b(?:avoid|exclude|without|never|not|no|don['’]t)\b", instruction, re.I):
                return [""]
            matches = re.findall(r'\bproject\s+dataset\s*[:=]?\s*["“]([^"”\n]{1,120})["”]', instruction, re.I)
            if len(matches) != len(re.findall(r"\bproject\s+dataset\b", instruction, re.I)):
                return [""]
            names.extend(name.strip() for name in matches)
    return list({name.casefold(): name for name in names}.values())


def project_dataset_name(plan):
    names = requested_project_names(plan) or []
    return names[0] if len(names) == 1 and names[0] else None


def required_resources(plan):
    if not eligible(plan):
        return ()
    review = getattr(plan, "objective_understanding", None)
    return tuple(n for n in (review.interpretation.needs or []) if n.required) if review else ()


def _text(*parts):
    return normalize("NFKC", " ".join(parts)).casefold()


def public_development_source(plan):
    """Require a unique compatible adapter. Reviewed details cannot replace the user's target."""
    if not eligible(plan) or requested_project_names(plan):
        return None
    review = getattr(plan, "objective_understanding", None)
    answers = [a.answer for a in getattr(review, "clarification_answers", ())]
    objective = _text(plan.objective, *answers)
    constraints = list(getattr(plan, "constraints", ()))
    if review:
        constraints.extend(getattr(review.interpretation, "declared_constraints", ()))
        constraints.extend(getattr(review.interpretation, "explicit_constraint_quotes", ()))
    limits = _text(objective, *constraints)
    if re.search(r"\b(?:project dataset|no datasets?|private data|proprietary)\b", limits):
        return None
    generated = bool(re.search(r"\bsynthetic\b", limits))
    if generated:
        if (not re.search(r"\b(?:use|generate|create|with|using|on)\s+(?:a\s+)?synthetic\b", limits)
                or re.search(r"\b(?:no|not|without|never|avoid|don't|real|measured)\s+(?:use\s+)?synthetic\b", limits)):
            return None
    elif public_lookup_restricted({"objective": objective, "constraints": constraints}, adaptive=True) or re.search(
                   r"\b(?:only use|use only)\b|"
                   r"\b(?:offline|local.only|no (?:external|network|downloads?|public|internet)|without (?:network|internet)|"
                   r"(?:do not|don't|never|without|avoid) (?:use|fetch|download|retrieve|access)\w*|"
                   r"uploaded (?:data|datasets?)|(?:local|project) (?:data|datasets?) only)\b", limits):
        return None

    needs = required_resources(plan)
    if review and review.interpretation.needs is not None and not needs:
        return None
    descriptions = [_text(n.resource, n.purpose) for n in needs]
    # A reviewed local or generated requirement can veto a public fallback.
    # A planner-proposed synthetic resource alone cannot authorize generation.
    if not generated and any(re.search(
        r"\b(?:synthetic|(?:project|local|private|uploaded|provided|existing|internal) "
        r"(?:data(?:sets?)?|observations?|measurements?|ratings?|files?))\b", description
    ) for description in descriptions):
        return None
    context = _text(limits, *descriptions)
    matches = []
    for source in SOURCES:
        if (source.ORIGIN == "synthetic") != generated or not source.matches_target(objective):
            continue
        relevant = [d for d in descriptions if source.matches_resource(d)]
        if descriptions and not relevant:
            continue
        if source.conflicts(context):
            continue
        if source.supports_objective(objective) or any(
            source.supports_objective(_text(objective, description)) for description in relevant
        ):
            matches.append(source)
    return matches[0] if len(matches) == 1 else None
