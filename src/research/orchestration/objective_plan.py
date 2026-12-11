"""Objective intake and the interpretation-only request for the existing planner."""

import json
import re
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
    if runtime is None or runtime.local_development:
        return None
    return next((route for route in runtime.config.routes if route.route_id == runtime.plan_route_id
                 and route.feature == "plan" and route.charge_class == "verified_zero"), None)


def interpret_objective(runtime, route, body, *, scope, operation_key, admit_operation=None, project_context=None):
    from ..intelligence.gateway import GatewayRequest

    request = GatewayRequest(kind="plan", max_output_tokens=2000, structured_contract=ObjectiveInterpretation,
        structured_input=json.dumps({
            "task": ("Interpret the request without proposing or authorizing execution. Preserve intent, problem, expected "
                     "outcomes, deliverables and verifiable success criteria. Keep these disjoint: explicit constraint quotes "
                     "are exact restrictive clauses from user text (not the entire goal); inferred constraints are justified "
                     "non-user requirements; assumptions are provisional defaults; unspecified information is unknown, "
                     "not a requirement or an assumption. Preserve every stated restriction, including negations. "
                     "Consider already supplied answers, references and scoped attachment metadata before asking. "
                     "Do not claim to have read attached contents, infer permissions, or invent facts. "
                     "Ask only when no reasonable default can preserve the intended target or materially correct outcome. "
                     "If the identity of the thing to analyze is unresolved and essential, ask which one; "
                     "otherwise state reasonable reversible defaults for presentation and other optional choices. "
                     "Each question must point to one unspecified item and explain why progress needs the answer. "
                     "Never re-ask an answered question. Do not solve the objective or select a workflow from keywords."),
            "input": body.model_dump(mode="json", exclude={"snapshot_id"}, exclude_defaults=True),
            "project_context": project_context or {},
        }, ensure_ascii=False))
    result = ObjectiveInterpretation.model_validate(
        runtime.gateway.invoke(route.route_id, request, scope=scope, operation_key=operation_key,
                               admit_operation=admit_operation).result)
    declared = list(dict.fromkeys(body.constraints))
    sources = (body.objective, *declared, *(item.answer for item in body.clarification_answers))
    if any(not any(quote in source for source in sources)
           or (_section_key(quote) == _section_key(body.objective) and quote not in declared)
           for quote in result.explicit_constraint_quotes):
        raise ValueError("Explicit constraints must be user-stated restrictions, not the objective itself.")
    answered = {_section_key(item.question) for item in body.clarification_answers}
    if any(_section_key(item.question) in answered for item in result.clarifying_questions):
        raise ValueError("Do not repeat an answered clarification.")
    return ObjectiveInterpretationView(**result.model_dump(), declared_constraints=declared)
