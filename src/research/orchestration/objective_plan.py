"""Objective intake and the interpretation-only request for the existing planner."""

import json
import re
from collections.abc import Mapping
from ..kernel.research_contracts import (
    ExecutionCapabilities, PlanStep, ResearchBlocker, ResourceRequirement,
    ObjectiveInterpretation, ObjectiveInterpretationInput, ObjectiveInterpretationView, _section_key,
)

OBJECTIVE_METHODS = {
    "exploratory_research": ("Exploratory research", "Start by checking what evidence already exists.",
                             "Which claims can be supported by existing evidence, and what would contradict them?"),
    "greenfield_engineering": ("Greenfield engineering", "Compare designs against measurable requirements before implementing one.",
                               "What minimum implementation would test the riskiest assumption?"),
    "algorithm_experimentation": ("Algorithm experimentation", "Define correctness cases and compare candidates on the same workload.",
                                  "Which input sizes and edge cases distinguish the alternatives?"),
    "architecture_comparison": ("Architecture comparison", "Compare viable options against the same operational constraints.",
                                "Which latency, reliability, cost or maintenance trade-offs rule out an option?"),
}


def resolve_method(body):
    if body.domain != "auto":
        return body.domain
    if body.snapshot_id:
        return "repository"
    return "exploratory_research"


def legacy_keyword_method(objective):
    """Reproduce pre-change request fingerprints, never select new work."""
    text = objective.lower()
    if re.search(r"\b(?:architecture|technology|framework|database)\b", text) and re.search(r"\b(?:compare|choose|evaluate)\b", text):
        return "architecture_comparison"
    if re.search(r"\b(?:algorithms?|benchmarks?|complexity)\b", text):
        return "algorithm_experimentation"
    if re.search(r"\b(?:build|design|implement|develop|prototype)\b", text):
        return "greenfield_engineering"
    return "exploratory_research"


def python_scope_conflicts(body, *, inference=False):
    """Explicit authored scope cannot be replaced by the Python lane."""
    review = body.objective_understanding
    authored = [body.objective, *body.constraints,
                *(answer.answer for answer in getattr(review, "clarification_answers", ()))]
    instructions = [*authored, *(review.interpretation.explicit_constraint_quotes
                                if review is not None and inference else ())]
    # Match a prohibited action or resource directly, not any mention later
    # in the clause (e.g. "no other experimental decision needs clarification").
    excluded = r"(?:code|coding|experiment\w*|execution"
    excluded += r"|runtime|dataset\w*|simulation\w*)" if inference else ")"
    verb = r"(?:writ\w*|generat\w*|produc\w*|run\w*|execut\w*|perform\w*|conduct\w*|us(?:e|ing)|requir\w*)"
    modifiers = r"(?:(?:any|a|an|the|actual|new|conventional|additional|external|further)\s+)*"
    resource = r"(?:split|runtime|metric|baseline|dataset|dependency|profile|evaluation contract|experiments?)"
    decision_note = re.compile(
        rf"\bno new {resource}(?:(?:\s*,\s*|\s+(?:and|or)\s+){resource})*"
        r" decision (?:is (?:needed|required)|needs to be made)\b", re.I,
    )
    prohibition = re.compile(
        rf"\b(?:no\s+{modifiers}{excluded}"
        rf"|(?:not|never|without|avoid|exclude|don't|do not)\s+"
        rf"(?:{verb}(?:\s*(?:,|\band\b|\bor\b)\s*{verb})*\s+)?{modifiers}{excluded})\b", re.I,
    )
    if any(prohibition.search(decision_note.sub("", text)) for text in instructions):
        return True
    # A required runtime in the model's needs is advisory, not authority
    # to replace a user-selected runtime or research-only methodology.
    alternative = r"(?:r|julia|java(?:script)?|node(?:\.js)?|matlab|rust"
    alternative += r"|pytorch|tensorflow|scikit[- ]learn|numpy|pandas)" if inference else ")"
    authored_method = re.compile(
        rf"(?:^|[.!?;\n]\s*)(?:please\s+)?"
        rf"(?:(?:(?:use|requires?|run in|implement in|work in|write in)\s+|runtime\s*:\s*){alternative}\b|"
        rf"(?:build|develop|train|fit|predict|forecast|implement)\s+[^.!?;\n]{{1,120}}?"
        rf"\b(?:in|using)\s+{alternative}\b|"
        r"(?:use|rely on)\s+(?:published\s+)?reported results\b)", re.I,
    )
    non_python = re.compile(
        r"\b(?:literature[- ]only|review[- ]only|"
        r"(?:no|not|never|without|avoid|exclude|don['\u2019]t|do not|refrain from)\s+"
        r"(?:(?:use|using)\s+)?(?:any\s+|the\s+)?python(?!\s+(?:packages?|dependencies|libraries|setup|installation)\b))\b", re.I,
    )
    return any(authored_method.search(text) or non_python.search(text) for text in authored)



def reviewed_python_draft(body):
    """Propose an existing numerical execution lane from signed semantic needs.

    This is not authorization. Ambiguous, unsupported or explicitly selected
    methods retain their current intake path. The evaluator still binds the
    exact dataset, comparator, runtime, metric and resource ceilings.
    """
    review = body.objective_understanding
    if (body.domain != "auto" or review is None or review.interpretation.clarifying_questions
            or body.snapshot_id or body.fixture or body.decision_benchmark or body.restricted_contract_id
            or body.python_evaluation_draft or body.generate_workspace or body.experiment_required
            or body.require_objective_completeness or body.external_references
            or (body.work_limits is not None and
                (body.work_limits.max_stages != 4 or body.work_limits.max_elapsed_seconds > 900))):
        return False
    kinds = {need.kind for need in (review.interpretation.needs or ()) if need.required}
    if python_scope_conflicts(body, inference=True):
        return False
    if not {"development_dataset", "evaluation_data"} <= kinds:
        return False
    authored = [body.objective, *body.constraints, *(answer.answer for answer in review.clarification_answers)]
    explicit = " ".join(authored)
    if "runtime" not in kinds:
        # An explicit user-authored runtime and measured build can supply
        # intent omitted by the model, but cannot provide any approved grants.
        if "dependency" in kinds:
            return False
        explicit_python_experiment = (
            any(re.search(r"(?:^|[.!?;\n]\s*)(?:please\s+)?(?:use|run in|implement in)\s+"
                          r"(?:the\s+)?(?:cpu(?:[- ]only)?\s+and\s+)?(?:the\s+)?"
                          r"python\s+(?:standard library|stdlib)\b", text, re.I)
                for text in authored)
            and any(re.search(r"(?:^|[.!?;\n]\s*)(?:please\s+)?"
                              r"(?:build|implement|develop|fit|train)\b[^.!?;\n]{0,120}"
                              r"\b(?:experimentally evaluate|independently (?:evaluate|score))\b",
                              text, re.I) for text in authored)
        )
        if not explicit_python_experiment:
            # If the user did not specify a Python runtime, require a local
            # empirical comparison in the verified interpretation.
            reviewed = review.interpretation
            comparison = " ".join([reviewed.intent, *reviewed.expected_outcomes,
                                   *reviewed.deliverables, *reviewed.success_criteria])
            if ("baseline" not in kinds or not re.search(r"\b(?:cpu|local(?:ly)?)\b", explicit, re.I)
                    or not re.search(r"\b(?:train\w*|fit|develop\w*|implement\w*|execut\w*|run)\b", comparison, re.I)
                    or not re.search(r"\bbaseline\b", comparison, re.I)
                    or not re.search(r"\b(?:measur\w*|evaluat\w*|scor\w*)\b", comparison, re.I)):
                return False
    from ..persistence.python_evaluation_packages import infer_development_metric

    return infer_development_metric(body.objective, clarification_answers=review.clarification_answers) is not None


def objective_plan(method, *, has_snapshot, has_fixture, automatic=False):
    if method in OBJECTIVE_METHODS:
        label, rationale, question = OBJECTIVE_METHODS[method]
        if automatic:
            label = "Objective review"
            rationale = ("No method has been selected. The starter review does not determine which "
                         "resources or execution permissions the objective needs.")
            question = "What outcome does the objective ask for, and what would verify it?"
        phases = [
            ("investigation", "Review project evidence", "Find prior scoped outcomes and identify what evidence is missing."),
            ("criteria", "Review evaluation criteria", "Record what an independent evaluation must establish."),
        ]
        return {
            "title": label, "methodology": method, "methodology_label": label,
            "methodology_rationale": rationale,
            "research_questions": [question, "What would change or disprove the conclusion?"],
            "evaluation_criteria": ["Use comparable inputs and documented constraints for each candidate.",
                                    "Separate observed evidence from assumptions and independently verify reported improvements."],
            "plan_steps": [PlanStep(id=phase, title=title, phase=phase, description=detail,
                                    deliverable="Scoped evidence receipt").model_dump(mode="json") for phase, title, detail in phases],
            "required_resources": [ResourceRequirement(kind="reference", label="Existing evidence or public references",
                status="optional", detail="The review can start with the objective alone.").model_dump(mode="json")],
            "blockers": [
                ResearchBlocker(code="AUTONOMOUS_PLANNING_UNAVAILABLE", severity="info",
                    summary="This proposal uses an offline planning rule.",
                    remediation="An approved objective model workflow is required to generate adaptive specialists or investigate external sources.").model_dump(mode="json"),
                ResearchBlocker(code="EXPERIMENT_EXECUTION_UNAVAILABLE", severity="info",
                    summary="Open-ended experiments need an approved execution method.",
                    remediation="Start the evidence review. Use a registered experiment when it matches your objective.").model_dump(mode="json"),
            ],
            "execution_capabilities": ExecutionCapabilities(can_start_run=True).model_dump(mode="json"),
        }
    methodology = "repository_optimization" if method == "repository" else method
    labels = {"repository_optimization": "Repository optimization", "rag_retrieval": "Retrieval evaluation",
              "controlled_computation": "Controlled computation"}
    if methodology in labels:
        label = labels[methodology]
        return {"title": label, "methodology": methodology, "methodology_label": label,
                "methodology_rationale": ("Review the pinned source and its dependencies." if has_snapshot else
                    "Use the registered workload and independent evaluator." if has_fixture else
                    "Review the required inputs for this method before running it.")}
    return {}


def objective_preview_route(runtime):
    if runtime is None:
        return None
    if runtime.local_development and runtime.plan_route_id != "local-dev:planner":
        return None
    charge_class = "metered" if runtime.local_development else "verified_zero"
    return next((route for route in runtime.config.routes if route.route_id == runtime.plan_route_id
                 and route.feature == "plan" and route.charge_class == charge_class), None)


_QUOTE_FORMATTING = {
    **dict.fromkeys("'\u2018\u2019\u02bc", "['\u2018\u2019\u02bc]"),
    **dict.fromkeys('"\u201c\u201d', '["\u201c\u201d]'),
    **dict.fromkeys("-\u2010\u2011", "[\u002d\u2010\u2011]"),
}


def _verbatim_constraint(quote, sources):
    if any(quote in source for source in sources):
        return quote
    # Match presentation differences only, then return a literal span from the input.
    unwrapped = quote.strip().strip('"\u201c\u201d\u2018\u2019\u00ab\u00bb')
    words = unwrapped.rstrip(".,;:?!\u2026\u3002\uff01\uff1f").split()
    if not words:
        return None
    pattern = r"\s+".join("".join(_QUOTE_FORMATTING.get(char, re.escape(char)) for char in word)
                           for word in words)
    for source in sources:
        match = re.search(pattern, source, re.IGNORECASE)
        if match:
            return match.group()
    return None


OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS_ENV = "RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS"


def objective_interpretation_output_tokens(runtime=None, *, environ: Mapping[str, str] | None = None,
                                           interactive=False) -> int:
    """Advertise a larger ceiling only for individually approved interactive previews."""
    from ..intelligence.gateway import PLAN_MAX_OUTPUT_TOKENS, WORKSPACE_OUTPUT_CEILING

    raw_env = environ if environ is not None else getattr(runtime, "_environ", None)
    raw = raw_env.get(OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS_ENV, "") if isinstance(raw_env, Mapping) else ""
    cleaned = raw.strip() if isinstance(raw, str) else ""
    if not cleaned:
        if interactive and getattr(runtime, "local_development", False):
            return 2 * WORKSPACE_OUTPUT_CEILING
        return PLAN_MAX_OUTPUT_TOKENS
    if not cleaned.isascii() or not cleaned.isdecimal():
        raise ValueError(
            f"{OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS_ENV} must be a positive integer."
        )
    limit = int(cleaned)
    if limit < 1:
        raise ValueError(
            f"{OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS_ENV} must be at least 1."
        )
    return limit


class PreviewGroundingError(ValueError):
    """Only fixed, non-provider diagnostics may reach the client."""


def _constraint_spans(body):
    from ..kernel.research_contracts import OBJECTIVE_QUOTE_LIMIT

    # Declared constraints already pass through exactly. Offer IDs only for
    # additional text, never an identifier mapped to model-authored wording.
    declared = {_section_key(item) for item in body.constraints}
    candidates = [*(item.answer for item in body.clarification_answers),
                  *re.split(r"(?<=[.!?])\s+|\n+", body.objective)]
    return {f"span-{index}": span for index, span in enumerate(dict.fromkeys(
        item.strip() for item in candidates if item.strip() and len(item.strip()) <= 240
        and _section_key(item) not in declared and _section_key(item) != _section_key(body.objective)
    )) if index < OBJECTIVE_QUOTE_LIMIT}


def _offered_span(quote, spans):
    # Presentation-only wrappers around a known exact ID; no fuzzy or
    # semantic inference, no composite ID-plus-explanation strings.
    if quote in spans:
        return spans[quote]
    if len(quote) >= 2 and (quote[0], quote[-1]) in {
            ("[", "]"), ('"', '"'), ("'", "'"), ("“", "”"), ("`", "`")}:
        return spans.get(quote[1:-1], quote)
    return quote


def interpret_objective(runtime, route, body, *, scope, operation_key, admit_operation=None, project_context=None,
                        approved_max_output_tokens=None, replay_only=False):
    from ..intelligence.gateway import GatewayRequest
    from ..kernel.research_contracts import OBJECTIVE_QUOTE_LIMIT

    spans = _constraint_spans(body)
    excluded = {"snapshot_id", "source_version_ids", "repo_context_id", "dataset_version_id",
                "reference_baseline_artifact_id"}
    if route.charge_class == "metered":
        excluded.add("restricted_contract_id")
    # Old browser tabs and acceptance batches may have approved the smaller
    # default. Never widen their allowance, or a configured limit, on dispatch.
    pinned = route.charge_class == "metered" and approved_max_output_tokens is not None
    output_allowance = objective_interpretation_output_tokens(runtime, interactive=pinned)
    if pinned:
        output_allowance = min(output_allowance, approved_max_output_tokens)
    request = GatewayRequest(kind="plan", max_output_tokens=output_allowance, structured_contract=ObjectiveInterpretation,
        structured_input=json.dumps({
            "task": (f"Complete one concise structured response within {output_allowance} output tokens. "
                     "Use short entries and avoid repeating content across fields. "
                     "Interpret the request without proposing or authorizing execution. Preserve intent, problem, expected "
                     "outcomes, deliverables and verifiable success criteria. Keep these fields disjoint. "
                     f"For explicit_constraint_quotes (at most {OBJECTIVE_QUOTE_LIMIT} entries), choose the key "
                     "of any item in user_spans that states an "
                     "additional restriction. Output only the key (for example span-2), with no explanation. "
                     "If there is no key covering a restriction, copy a continuous literal substring from the "
                     "objective or clarification answer, not the entire goal. Never summarize or paraphrase a quote. "
                     "The application already preserves every input.constraints item verbatim; follow these "
                     "constraints but do not repeat them in explicit_constraint_quotes. Inferred constraints are justified "
                     "non-user requirements; assumptions are provisional defaults; unspecified information is unknown, "
                     "not a requirement or an assumption. Preserve every stated restriction, including negations. "
                     "Consider already supplied answers, references and scoped attachment metadata before asking. "
                     "Do not claim to have read attached contents, infer permissions, or invent facts. "
                     "Ask only when no reasonable default can preserve the intended target or materially correct outcome. "
                     "If the identity of the thing to analyze is unresolved and essential, ask which one; "
                     "otherwise state reasonable reversible defaults for presentation and other optional choices. "
                     "For each clarification copy exactly one distinct string from unspecified_information into "
                     "missing_information without paraphrasing. Explain why progress needs the answer. "
                     "Never re-ask an answered question. Do not solve the objective or choose a methodology. "
                     "Return needs as a list of up to six distinct resources relevant to the success criteria. "
                     "Every needs entry must include all four keys: kind (schema value), resource (specific name), "
                     "purpose (why it matters), required (JSON boolean true or false). Check each entry before returning. "
                     "Distinguish literature, public references and "
                     "project knowledge from actual datasets, repositories, dependencies, runtimes, metrics, "
                     "test cases, baselines and specialist expertise. Only request what this task depends on. "
                     "Keep development_dataset separate from evaluation_data. Do not put evaluation labels in needs. "
                     "If selected_inputs.frozen_development_binding is true, the selected dataset already has fixed "
                     "training and development assignments; do not ask the user for case IDs or another split. "
                     "That binding is not evaluator approval and does not grant access to labels or other partitions. "
                     "If selected_inputs.selected_reference_present is true, a reference is already selected. "
                     "Do not ask the user to identify or replace it; independent approval is still required. "
                     "When a claim requires measured model performance, name the task-specific development dataset "
                     "and its inputs and targets, the comparison baseline and independent evaluation data. "
                     "Distinguish synthetic development examples from representative evidence. Literature alone "
                     "cannot verify a new model's performance. Do not invent data sources or access rights. "
                     "For each, explain its purpose and what would remain unresolved without it. Mark required true "
                     "only if a supported answer depends on it. Respect constraints and clarification answers. "
                     "Consider supplied materials without assuming availability or access. Do not assume a dataset, "
                     "runtime, external search or experiment is needed. Return [] for self-contained work. "
                     "Do not request permission, issue commands, or claim anything was obtained. "
                     "Keep the preview compact. Prefer one short phrase per item. Group related needs and avoid "
                     "repeating the goal or background. Use empty lists for optional sections without evidence. "
                     "Return only the JSON object."),
            "user_spans": spans,
            "input": body.model_dump(mode="json", exclude=excluded, exclude_defaults=True),
            "project_context": project_context or {},
        }, ensure_ascii=False))
    replay_options = {"replay_only": True} if replay_only else {}
    result = ObjectiveInterpretation.model_validate(
        runtime.gateway.invoke(route.route_id, request, scope=scope, operation_key=operation_key,
                               admit_operation=admit_operation, **replay_options).result)
    declared = list(dict.fromkeys(body.constraints))
    sources = (body.objective, *declared, *(item.answer for item in body.clarification_answers))
    quotes = []
    for quote in result.explicit_constraint_quotes:
        quote = _verbatim_constraint(_offered_span(quote, spans), sources)
        if quote is None:
            raise PreviewGroundingError("The planner attributed a restriction that could not be matched to your wording.")
        if _section_key(quote) == _section_key(body.objective) and quote not in declared:
            raise PreviewGroundingError("The planner treated the entire objective as a restriction.")
        quotes.append(quote)
    answered = {_section_key(item.question) for item in body.clarification_answers}
    if any(_section_key(item.question) in answered for item in result.clarifying_questions):
        raise PreviewGroundingError("The planner repeated a question you already answered.")
    group_features = None
    for source in sources:
        for line in source.splitlines():
            match = re.fullmatch(r"\s*Group split by exact predictor headers:\s*(.*)", line, re.IGNORECASE)
            if match:
                try:
                    selected = json.loads(match[1])
                    if (not isinstance(selected, list) or not 1 <= len(selected) <= 100
                            or any(type(header) is not str or not 1 <= len(header) <= 160
                                   or header != header.strip() or not header.isprintable() for header in selected)
                            or len(set(selected)) != len(selected)
                            or group_features is not None and sorted(selected) != group_features):
                        raise ValueError
                    group_features = sorted(selected)
                except ValueError as error:
                    raise PreviewGroundingError("Declare one grouping split with a JSON list of distinct exact predictor headers.") from error
    return ObjectiveInterpretationView(**(result.model_dump() | {
        "explicit_constraint_quotes": list(dict.fromkeys(quotes)), "declared_constraints": declared,
        **({"dataset_group_features": group_features} if group_features is not None else {}),
    }))
