"""Opt-in, network-free transport for one synthetic narrative UI fixture.

Not an application startup path or a provider. Do not mount in a normal app.
"""
import json
from types import SimpleNamespace

from research.kernel.research_contracts import ObjectiveInterpretation, ObjectiveInterpretationView, ReviewedObjective
from research.orchestration.objective_research import (
    InvestigationMethod, ObjectiveSynthesis, SpecialistResult, _plan_character_limits,
)


MODEL = "test/isolated-euler-fixture"
SYNTHETIC_KEY = "recursion-isolated-euler-test-only"
OBJECTIVE = "Does an Euler trail imply a Hamiltonian path in a finite undirected graph?"
CONSTRAINT = "Give a proof or counterexample. No code, web access, or dataset."
CRITERION = "Provide a checkable counterexample or proof under explicitly stated graph assumptions."
PROOF = ("No. Take three triangles sharing exactly one vertex and otherwise disjoint. The graph is connected "
         "and all degrees are even, so it has an Euler circuit. Removing the common vertex leaves three "
         "components. Removing one vertex from any Hamiltonian path leaves at most two path segments, "
         "so the graph cannot have a Hamiltonian path.")
_SPECIALIST = {"role": "Graph counterexample reviewer", "question": OBJECTIVE, "profile": "research"}
_RESPONSES = {
    ObjectiveInterpretation: {
        "intent": "Test whether one graph traversal property implies another.", "problem": OBJECTIVE,
        "expected_outcomes": ["Distinguish edge and vertex traversal."], "deliverables": ["A proof or counterexample."],
        "explicit_constraint_quotes": [], "inferred_constraints": [],
        "assumptions": ["A finite undirected simple graph suffices for a counterexample."],
        "success_criteria": [CRITERION], "unspecified_information": [], "clarifying_questions": [], "needs": [],
    },
    InvestigationMethod: {"title": "Euler and Hamiltonian paths", "interpretation": OBJECTIVE,
                          "methodology": "Construct a counterexample and check its degree and connectivity properties.",
                          "questions": [OBJECTIVE], "success_criteria": [CRITERION], "specialists": [_SPECIALIST]},
    SpecialistResult: {"open_questions": [], "approaches": [{"title": "Three triangles sharing a vertex",
        "hypothesis": PROOF, "proposed_test": "Check degrees and count components after removing the shared vertex.",
        "claims": []}]},
    ObjectiveSynthesis: {"answer": PROOF, "reasoning": ["A path can pass through the shared vertex only once."],
                         "limitations": ["This is a deductive counterexample, not independent proof verification."],
                         "criterion_verdicts": [{"criterion_index": 0, "verdict": "met",
                                                 "reason": "The construction separates the two graph properties."}]},
}
_REVIEW = ReviewedObjective(interpretation=ObjectiveInterpretationView(
    **_RESPONSES[ObjectiveInterpretation], declared_constraints=[CONSTRAINT])).model_dump(mode="json")
_COMMON = {"task", "objective", "constraints", "objective_understanding"}
_FIELDS = {
    InvestigationMethod: _COMMON | {"experiment", "prior_outcome", "resource_matches", "max_characters_per_field"},
    SpecialistResult: _COMMON | {"specialist", "criteria", "methodology", "experiment", "experiment_instruction",
                                 "evidence", "earlier_audit"},
    ObjectiveSynthesis: _COMMON | {"criteria", "open_gaps", "methodology", "specialist_notes", "evidence", "citation_audit"},
}
_TRANSPORT_FIELDS = {"model", "messages", "api_key", "response_format", "timeout", "num_retries", "fallbacks",
                     "caching", "no-log", "drop_params", "max_tokens", "temperature"}


def fixed_narrative_completion(**request):
    """LiteLLM completion seam restricted to this fixture's synthetic route and inputs."""
    if (request.get("model") != MODEL or request.get("api_key") != SYNTHETIC_KEY
            or set(request) - _TRANSPORT_FIELDS or request.get("fallbacks") or request.get("num_retries")):
        raise ValueError("The narrative fixture refuses external routes and credentials.")
    contract = request.get("response_format")
    if not isinstance(contract, type) or contract not in _RESPONSES:
        raise ValueError("The narrative fixture does not implement this operation.")
    try:
        body = json.loads(request["messages"][-1]["content"])
        authored = body["input"] if contract is ObjectiveInterpretation else body
        context = body.get("project_context", {})
        allowed_context = not context or context == {"project_name": "Isolated Narrative QA"}
        input_keys = {"objective", "constraints", "requested_method", "draft_code", "require_experiment"}
        if authored.get("objective") != OBJECTIVE or authored.get("constraints") != [CONSTRAINT] or not allowed_context:
            raise ValueError
        if contract is ObjectiveInterpretation:
            if (set(body) - {"task", "user_spans", "input", "project_context"} or set(authored) - input_keys
                    or authored.get("requested_method") != "auto" or authored.get("draft_code")
                    or authored.get("require_experiment")):
                raise ValueError
        elif (set(authored) - _FIELDS[contract] or authored.get("objective_understanding") != _REVIEW
                or any(authored.get(key) for key in ("experiment", "prior_outcome", "resource_matches", "evidence",
                                                     "earlier_audit"))):
            raise ValueError
        if (contract is InvestigationMethod and authored.get("max_characters_per_field")
                != _plan_character_limits(contract.model_json_schema())):
            raise ValueError
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise ValueError("The narrative fixture requires its exact no-code objective and unbound inputs.") from None
    response = contract.model_validate(_RESPONSES[contract]).model_dump_json()
    return SimpleNamespace(id="isolated-euler-fixture", model=MODEL,
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=response))],
        usage=SimpleNamespace(prompt_tokens=40, completion_tokens=60), _hidden_params={"response_cost": 0.0})
