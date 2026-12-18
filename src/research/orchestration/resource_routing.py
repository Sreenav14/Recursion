"""Route reviewed evidence needs only within already admitted assignments."""

import re


def _words(text):
    return set(re.findall(r"[^\W_]{3,}", text.casefold())) - {
        "and", "the", "for", "with", "review", "check", "compare", "evidence", "research",
    }


def assign_needs(needs, matches, specs, admitted):
    """Prioritize missing requirements, then distribute leads by topic and workload."""
    topics = {i: _words(f"{specs[i].role} {specs[i].question}") for i in admitted}
    routes = {i: [] for i in admitted}
    if not routes:
        return routes
    order = sorted((n for n in range(len(needs)) if matches[n]["status"] != "evaluator_input"), key=lambda n: (not needs[n].required, bool(matches[n]["source_ids"])))
    for n in order:
        subject = _words(needs[n].resource)
        purpose = _words(needs[n].purpose)

        def priority(i):
            relevance = 2 * len(subject & topics[i]) + len(purpose & topics[i])
            return relevance, -len(routes[i]), -i

        routes[max(routes, key=priority)].append(n)
    return routes


def prioritize_sources(indices, matches, internal, public):
    """Give each assigned need a first candidate before filling spare context.

    Keep existing per-origin ceilings. A match is a lead, never proof or access.
    """
    pool = {}
    for row in [*internal, *public]:
        pool.setdefault(row["id"], row)
    project = {row["id"] for row in internal}
    remaining = {True: 2 if public else 5, False: len(public)}
    selected = {}

    def take(key):
        origin = key in project
        if key in pool and remaining[origin] and key not in selected:
            selected[key] = pool[key]
            remaining[origin] -= 1
            return True
        return False

    for index in indices:
        candidates = matches[index]["source_ids"]
        if not selected.keys().isdisjoint(candidates):
            continue
        for key in candidates:
            if take(key):
                break
    for key in pool:
        take(key)
    return list(selected.values())


def plan_requirements(review, *, objective="", constraints=(), python_draft=False, dataset=None,
                      reference=None, metric=None, prepared_reference=None):
    """Project reviewed needs and explicit evaluation prerequisites into the signed plan."""
    from ..evaluation.baseline_intent import requires_selected_reference
    from ..kernel.research_contracts import ResourceRequirement

    if review is None or (review.interpretation.needs is None and not python_draft):
        return None
    rows = []

    def add(kind, label, detail, required=True):
        rows.append(ResourceRequirement(kind=kind, label=label, required=required,
                                        status="pending" if required else "optional", detail=detail))

    for need in review.interpretation.needs or ():
        add(need.kind or "unclassified", need.resource, need.purpose, need.required)

    def require(kind, label, detail):
        candidates = [r for r in rows if r.kind == kind]
        if not candidates:
            add(kind, label, detail)
        elif len(candidates) == 1:
            rows[rows.index(candidates[0])] = candidates[0].model_copy(update={"required": True, "status": "pending"})
        elif not any(r.required for r in candidates):
            add(kind, label, detail)

    measured = any(r.required and r.kind == "evaluation_data" for r in rows)
    if python_draft or measured:
        if python_draft:
            require("development_dataset", "Development inputs", "Prepare inputs for the proposed experiment.")
            require("evaluation_data", "Independent evaluation data", "Keep scoring cases separate from training.")
            require("runtime", "Approved Python environment", "Check compatibility and isolation before running code.")
        if python_draft or requires_selected_reference(objective, review.clarification_answers, constraints):
            require("baseline", "Comparison baseline", "Verify the reference method on the same evaluation cases.")
        if python_draft or metric:
            require("metric", "Scoring rule", "Define how to measure the requested outcome.")
        # A pin confirms an input, never permission to use it or an independent result.
        for kind, value in (("development_dataset", dataset and dataset["name"]),
                            ("baseline", (reference and "Selected reference workspace") or
                             (prepared_reference and f"Prepared reference: {prepared_reference.method}")),
                            ("metric", metric)):
            matches = [r for r in rows if r.kind == kind and r.required]
            if value and len(matches) == 1:
                row = matches[0]
                rows[rows.index(row)] = row.model_copy(update={
                    "detail": f"{row.detail} Selected for review — {value}.", "status": "available",
                })
    return [row.model_dump(mode="json") for row in rows]


def prepared_dataset_needs(needs, plan):
    dataset = plan.get("development_dataset") or {}
    label = dataset.get("verified_source")
    if not label or not dataset.get("version_id") or not plan.get("approved_python_package_selector"):
        return set()
    generic = set("the a an public development training dataset datasets data set for of from average".split())
    def terms(value):
        return set(re.findall(r"[^\W_]+", value.casefold())) - generic

    available = terms(label)
    bound = set()
    for i, need in enumerate(needs or ()):
        if need.kind not in (None, "development_dataset"):
            continue
        if need.kind is None and not re.search(r"\bdata(?:set)?\b", need.resource, re.I):
            continue
        if re.search(r"\b(test|holdout|validation|citation|literature|license|documentation|latest)\b",
                     f"{need.resource} {need.purpose}", re.I):
            continue
        requested = terms(need.resource)
        if len(requested) >= 2 and requested <= available:
            bound.add(i)
    return bound


def evaluator_needs(needs, benchmark):
    """Recognize explicitly supplied decision cohorts, never unrelated external datasets."""
    if not benchmark or not needs:
        return set()
    bound = set()
    for index, need in enumerate(needs):
        words = set(re.findall(r"\w+", need.resource.casefold()))
        if not words.intersection({"supplied", "provided", "attached"}):
            continue
        if not words.intersection({"cases", "cohorts", "examples", "benchmark"}):
            continue
        if words.intersection({"holdout", "validation", "test"}) and not benchmark.holdout_cases:
            continue
        # Unknown qualifiers may describe a different required input.
        if words <= set(("the supplied provided attached synthetic decision development validation holdout "
                         "test cases cohorts examples data with and or reference labels labeled labelled "
                         "expected outcomes ground truth input benchmark for evaluation training").split()):
            bound.add(index)
    return bound
