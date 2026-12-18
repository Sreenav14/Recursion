"""Checkpoint and validate one model-authored edit to a scored v2 workspace."""

import ast
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isclose, isfinite
import re
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from pydantic import Field, StringConstraints, TypeAdapter, model_validator

from ..evaluation.research_metrics import ResearchMetricResult, ResearchMetricSpec
from ..experiments.workspace import ExperimentalWorkspace, FilePath
from ..intelligence.gateway import GatewayRequest, PLAN_MAX_OUTPUT_TOKENS
from ..kernel import Scope, fingerprint
from ..kernel.contracts import Contract
from .checkpoints import invoke_or_resume


OBJECT_REVISION_JOB_TYPE = "object_research_v2_model_revision"
OBJECT_REVISION_OPERATION_PREFIX = "object-research-v2-revision:"
OBJECT_REVISION_OUTPUT_TOKENS = 1800

_OBJECT_REVISION_TASK = (
    "Review this independent development aggregate and exact editable parent source. "
    "The candidate missed the improvement threshold. Compare scores in the metric's direction. "
    "Inspect the implementation for a generalizable correction. Prefer a testable change "
    "to the algorithm when supported. Stop if no defensible change exists. Never tune to the score, "
    "hardcode outputs or make cosmetic edits. Preserve the entrypoint and input/output contract. "
    "Propose up to two complete replacement files, or stop; no new files, dependencies, "
    "data, evaluator code, isolation changes, or claimed results. Match each parent file digest. "
    "Use only the supplied source and this aggregate; syntax review is not evidence of improvement. "
    "An aggregate gap is not a diagnosis. Test the hypothesis with training-only residuals or "
    "validation when available; never fit or select on development inputs or identifiers. "
    "Preserve data partitioning, deterministic seeds and resource bounds."
)

_MAX_ITERATIONS = 16
_MAX_SOURCE_TEXT = 10_000
_HASH = re.compile(r"[a-f0-9]{64}")
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class _WithoutDocumentation(ast.NodeTransformer):
    def visit_Expr(self, node):
        return None if isinstance(node.value, ast.Constant) else node


class ObjectSourceEdit(Contract):
    path: FilePath
    parent_file_sha256: Digest
    content: Annotated[str, StringConstraints(min_length=1, max_length=6000)]


class ObjectRevisionResponse(Contract):
    action: Literal["revise", "stop"]
    edits: Annotated[list[ObjectSourceEdit], Field(max_length=2)]

    @model_validator(mode="after")
    def one_valid_action(self):
        if (self.action == "revise") != bool(self.edits) or len({edit.path for edit in self.edits}) != len(self.edits):
            raise ValueError("Revise requires distinct edits and stop must have no edits")
        return self


@dataclass(frozen=True)
class ObjectResearchRevision:
    manifest: dict
    next_iteration: int
    proposal_sha256: str


class _RevisionState(TypedDict, total=False):
    input_sha256: str
    proposal: dict | None


def _is_sha(value):
    return type(value) is str and _HASH.fullmatch(value) is not None


def _is_number(value):
    return type(value) in (int, float) and abs(value) <= 10**12 and isfinite(value)


def _measured_improvement(result):
    delta = result.candidate_score - result.baseline_score
    return delta if result.direction == "maximize" else -delta


def _verified_aggregate(result):
    if type(result) is not ResearchMetricResult:
        raise TypeError("Expected a verified development aggregate")
    spec = ResearchMetricSpec(result.metric, result.k)
    values = (result.baseline_score, result.candidate_score, result.candidate_minus_baseline, result.improvement)
    if (result.direction != spec.direction or type(result.samples) is not int or not 1 <= result.samples <= 1_000_000
            or not all(_is_number(value) for value in values)
            or not _is_sha(result.baseline_receipt_sha256) or not _is_sha(result.candidate_receipt_sha256)
            or result.baseline_receipt_sha256 == result.candidate_receipt_sha256):
        raise ValueError("Invalid independently evaluated development aggregate")
    baseline, candidate, delta, improvement = values
    upper = 1 if spec.metric in ("recall_at_k", "ndcg_at_k") else 10**12
    computed = candidate - baseline
    measured = _measured_improvement(result)
    if (not 0 <= baseline <= upper or not 0 <= candidate <= upper
            or not isclose(delta, computed)
            or not isclose(improvement, measured)):
        raise ValueError("Development score arithmetic does not match its metric")
    return {
        "metric": spec.metric, "k": spec.k, "direction": spec.direction, "samples": result.samples,
        "baseline_score": baseline, "candidate_score": candidate, "improvement": measured,
    }


def revision_aggregate_from_object_result(
    row: dict | None, *, comparison_id: UUID, prior_version: str, baseline_receipt_sha256: str,
    candidate_receipt_sha256: str,
) -> ResearchMetricResult | None:
    """Adapt the trusted scoped ar.read_object_research row, not the public API.

    The acting worker must join/load the exact evaluation-job ID, plan scope,
    independent receipt pair and development-only cohort in its fenced control
    transaction. This adapter does not authorize a provider call or a new run.
    """
    expected = (baseline_receipt_sha256, candidate_receipt_sha256)
    if (type(comparison_id) is not UUID or comparison_id.int == 0 or not _is_sha(prior_version)
            or not all(map(_is_sha, expected)) or expected[0] == expected[1]):
        raise ValueError("Expected trusted development comparison pins")
    if row is None:
        return None
    if (type(row) is not dict or str(row.get("comparison_id")) != str(comparison_id)
            or row.get("workspace_version_sha256") != prior_version):
        raise ValueError("Object score row does not match the revision parent")
    score = row.get("result")
    if row.get("status") != "succeeded":
        if score is not None:
            raise ValueError("Object score cannot precede successful independent evaluation")
        return None
    if type(score) is not dict or set(score) != set(ResearchMetricResult.__dataclass_fields__):
        raise ValueError("Succeeding object evaluation has no exact published aggregate")
    if (score["baseline_receipt_sha256"], score["candidate_receipt_sha256"]) != expected:
        raise ValueError("Object score does not match the pinned independent receipt pair")
    value = ResearchMetricResult(**score)
    _verified_aggregate(value)
    return value


def object_revision_operation(scope: Scope, plan_id: UUID, comparison_id: UUID, evaluation_job_id: UUID,
                              iteration: int) -> str:
    """Stable operation id shared by the durable job, graph, and provider ledger."""
    if (type(scope) is not Scope or any(type(value) is not UUID or value.int == 0 for value in
                                      (scope.workspace_id, scope.project_id, plan_id, comparison_id, evaluation_job_id))
            or type(iteration) is not int or not 1 <= iteration < _MAX_ITERATIONS):
        raise ValueError("Expected an exact object model revision identity")
    identity = fingerprint([scope.model_dump(mode="json"), str(plan_id), str(comparison_id), str(evaluation_job_id),
                            iteration])
    return f"{OBJECT_REVISION_OPERATION_PREFIX}{identity}"


def _verified_diagnostics(items):
    operations = frozenset(("python_syntax", "python_development_tests"))
    outcomes = frozenset(("passed", "failed", "no_tests_collected", "unavailable"))
    if type(items) not in (list, tuple) or len(items) > 2:
        raise ValueError("Invalid workspace diagnostic summary")
    keys = []
    summary = []
    for item in items:
        if (type(item) is not dict or set(item) != {"operation", "outcome"}
                or type(item["operation"]) is not str or item["operation"] not in operations
                or type(item["outcome"]) is not str or item["outcome"] not in outcomes
                or (item["outcome"] == "no_tests_collected" and item["operation"] != "python_development_tests")):
            raise ValueError("Unexpected workspace diagnostic field")
        keys.append(item["operation"])
        summary.append(dict(item))
    if keys != sorted(set(keys)):
        raise ValueError("Workspace diagnostic summaries must be unique and ordered")
    return summary


def _repair_contract(aggregate, minimum):
    gain = aggregate["improvement"]
    return {
        "minimum_development_improvement": minimum,
        "additional_gain_needed": max(0, minimum - gain),
        "repair_focus": (
            "Audit the data transformation and scoring direction before changing model complexity."
            if gain < 0 else
            "Check for a degenerate or baseline-equivalent prediction path and use informative inputs."
            if gain == 0 else
            "Preserve the measured gain and isolate one plausible residual error source."
        ),
    }


def _revision_allowance(sources):
    largest = sorted((len(row["content"]) for row in sources), reverse=True)[:2]
    return min(PLAN_MAX_OUTPUT_TOKENS, max(OBJECT_REVISION_OUTPUT_TOKENS, 350 + sum(largest) // 3))


def build_object_revision_request(*, result: ResearchMetricResult, prior_manifest: dict, prior_version: str,
                                  editable_paths: tuple[str, ...], minimum_improvement: float, workspace_diagnostics: tuple = ()) -> GatewayRequest:
    """Build the exact request for the fenced admission record, without any disclosure."""
    aggregate = _verified_aggregate(result)
    if not _is_number(minimum_improvement) or minimum_improvement < 0:
        raise ValueError("Invalid development improvement threshold")
    prior, editable, editable_hashes = _editable_parent(prior_manifest, prior_version, editable_paths)
    outbound = {
        "task": _OBJECT_REVISION_TASK,
        "aggregate": aggregate,
        "parent_entrypoint": prior.entrypoint,
        "execution_contract": _repair_contract(aggregate, minimum_improvement),
        "editable_source": [{"path": path, "parent_file_sha256": editable_hashes[path], "content": editable[path].content}
                            for path in sorted(editable)],
    }
    diagnostics = _verified_diagnostics(workspace_diagnostics)
    if diagnostics:
        outbound["workspace_diagnostics"] = diagnostics
    prompt = json.dumps(outbound, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(prompt) > 18_000:
        raise ValueError("Object revision prompt exceeds the existing gateway context limit")
    return GatewayRequest(kind="plan", structured_input=prompt, structured_contract=ObjectRevisionResponse,
                          max_output_tokens=_revision_allowance(outbound["editable_source"]))


def verify_object_revision_request(request: GatewayRequest) -> None:
    """Reject extra fields and unbounded data at the provider boundary."""
    try:
        outbound = json.loads(request.structured_input)
        fields = {"task", "aggregate", "parent_entrypoint", "execution_contract", "editable_source"}
        if (type(outbound) is not dict or set(outbound) not in (fields, fields | {"workspace_diagnostics"})
                or outbound["task"] != _OBJECT_REVISION_TASK):
            raise ValueError
        if "workspace_diagnostics" in outbound and not _verified_diagnostics(outbound["workspace_diagnostics"]):
            raise ValueError
        aggregate = outbound["aggregate"]
        if (type(aggregate) is not dict or set(aggregate) !=
                {"metric", "k", "direction", "samples", "baseline_score", "candidate_score", "improvement"}):
            raise ValueError
        spec = ResearchMetricSpec(aggregate["metric"], aggregate["k"])
        baseline, candidate = aggregate["baseline_score"], aggregate["candidate_score"]
        _verified_aggregate(ResearchMetricResult(
            spec.metric, spec.k, aggregate["direction"], aggregate["samples"], baseline, candidate,
            candidate - baseline, aggregate["improvement"], "0" * 64, "1" * 64,
        ))
        contract = outbound["execution_contract"]
        if (type(contract) is not dict or "minimum_development_improvement" not in contract
                or not _is_number(contract["minimum_development_improvement"])
                or contract["minimum_development_improvement"] < 0
                or contract != _repair_contract(aggregate, contract["minimum_development_improvement"])):
            raise ValueError
        TypeAdapter(FilePath).validate_python(outbound["parent_entrypoint"], strict=True)
        sources = outbound["editable_source"]
        if type(sources) is not list or not 1 <= len(sources) <= 6:
            raise ValueError
        files = [ObjectSourceEdit.model_validate(item) for item in sources]
        paths = [file.path for file in files]
        if (request.output_allowance != _revision_allowance(sources)
                or paths != sorted(set(paths)) or sum(len(file.content) for file in files) > _MAX_SOURCE_TEXT
                or any(not file.path.endswith(".py") or "\x00" in file.content
                       or sha256(file.content.encode("utf-8")).hexdigest() != file.parent_file_sha256 for file in files)
                or request.structured_input != json.dumps(outbound, ensure_ascii=False, allow_nan=False,
                                                          separators=(",", ":"))):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Invalid aggregate-only object revision request.") from None



def _editable_parent(prior_manifest, prior_version, editable_paths):
    prior = ExperimentalWorkspace.verify_manifest(prior_manifest, expected_version=prior_version)
    if (type(editable_paths) is not tuple or not 1 <= len(editable_paths) <= 6
            or any(type(path) is not str for path in editable_paths) or len(set(editable_paths)) != len(editable_paths)):
        raise ValueError("Expected bounded, approved editable source paths")
    allowed = set(editable_paths)
    editable = {item.path: item for item in prior.files
                if item.path in allowed and item.kind == "source" and item.path.endswith(".py")}
    if allowed != editable.keys() or sum(len(item.content) for item in editable.values()) > _MAX_SOURCE_TEXT:
        raise ValueError("Editable source must be reviewed, existing Python and fit the prompt budget")
    editable_hashes = {row["path"]: row["sha256"] for row in prior.manifest()["files"] if row["path"] in allowed}
    return prior, editable, editable_hashes



def checkpointed_object_research_revision(
    checkpointer, *, scope: Scope, plan_id: UUID, comparison_id: UUID, evaluation_job_id: UUID,
    result: ResearchMetricResult, prior_manifest: dict, prior_version: str, baseline_version: str,
    environment_sha256: str, evaluation_contract_sha256: str, editable_paths: tuple[str, ...],
    iteration: int, iteration_limit: int, minimum_improvement: float, remaining_model_calls: int,
    route: str, call, alive, validate_child, tried_workspace_sha256: tuple[str, ...] = (),
    workspace_diagnostics: tuple = (),
) -> ObjectResearchRevision | None:
    """Use a budgeted model operation or stop without changing original evidence.

    The caller must load this development (never holdout) aggregate from the
    succeeded independent evaluation, join it to this exact scope, comparison,
    pair of receipts, manifests, frozen contract and execution environment,
    and supply immutable budget/history policy from the fenced durable job.
    The call must use the existing durable provider-operation ledger. This
    checkpoint is not approval, publication, a second score, or a new charge
    authority. validate_child verifies the shared frozen profile constraints
    locally; fresh independent execution admission is still required.
    """
    from langgraph.graph import END, START, StateGraph

    if (type(scope) is not Scope or any(type(value) is not UUID or value.int == 0 for value in
                                      (scope.workspace_id, scope.project_id, plan_id, comparison_id, evaluation_job_id))
            or not all(_is_sha(value) for value in (prior_version, baseline_version, environment_sha256,
                                                     evaluation_contract_sha256)) or prior_version == baseline_version):
        raise ValueError("Expected scoped, pinned development comparison identifiers")
    if (any(type(value) is not int for value in (iteration, iteration_limit, remaining_model_calls))
            or not 1 <= iteration <= iteration_limit <= _MAX_ITERATIONS
            or not 0 <= remaining_model_calls <= _MAX_ITERATIONS
            or not _is_number(minimum_improvement) or minimum_improvement < 0):
        raise ValueError("Invalid approved object revision budget or success threshold")
    if type(route) is not str or not 1 <= len(route.strip()) <= 160:
        raise ValueError("Expected a configured model route")
    if (type(tried_workspace_sha256) is not tuple or len(tried_workspace_sha256) > _MAX_ITERATIONS + 1
            or not all(_is_sha(value) for value in tried_workspace_sha256)):
        raise ValueError("Invalid trusted workspace history")
    request = build_object_revision_request(
        result=result, prior_manifest=prior_manifest, prior_version=prior_version,
        editable_paths=editable_paths, minimum_improvement=minimum_improvement, workspace_diagnostics=workspace_diagnostics,
    )
    _, editable, editable_hashes = _editable_parent(prior_manifest, prior_version, editable_paths)

    def require_active():
        if not alive():
            raise RuntimeError("Object revision lease is no longer active")

    require_active()
    gain = _measured_improvement(result)
    if (iteration == iteration_limit or remaining_model_calls == 0
            or (gain > 0 and gain >= minimum_improvement)):
        return None

    binding = {
        "scope": scope.model_dump(mode="json"), "plan": str(plan_id), "comparison": str(comparison_id),
        "evaluation": str(evaluation_job_id), "evidence": asdict(result), "parent": prior_version,
        "baseline": baseline_version, "environment": environment_sha256, "evaluation_contract": evaluation_contract_sha256,
        "route": route, "request": json.loads(request.structured_input), "iteration": iteration, "iteration_limit": iteration_limit,
        "remaining_model_calls": remaining_model_calls, "tried": sorted(tried_workspace_sha256),
    }
    input_sha = fingerprint(binding)
    operation = object_revision_operation(scope, plan_id, comparison_id, evaluation_job_id, iteration)

    def propose(state):
        require_active()
        if state.get("input_sha256") != input_sha:
            raise ValueError("Object revision checkpoint inputs changed")
        raw = call(route, operation, request)
        require_active()
        try:
            advice = ObjectRevisionResponse.model_validate(raw)
            if advice.action == "stop":
                return {"proposal": None}
            from ..experiments.workspace_ide import CandidateWorkspaceIDE, FileEdit, PatchRequest

            edits = []
            for edit in advice.edits:
                if (edit.path not in editable or edit.parent_file_sha256 != editable_hashes[edit.path]
                        or edit.content == editable[edit.path].content):
                    raise ValueError("Object revision proposed an unapproved or unchanged source edit")
                proposed = ast.parse(edit.content, filename=edit.path)
                original = ast.parse(editable[edit.path].content, filename=edit.path)
                # Editing docstrings or adding standalone literals changes the AST
                # but not the computation. Preserve literals used in expressions.
                strip = _WithoutDocumentation()
                if ast.dump(strip.visit(proposed)) == ast.dump(strip.visit(original)):
                    raise ValueError("Cosmetic changes cannot trigger another scored experiment")
                edits.append(FileEdit(path=edit.path, old_sha256=edit.parent_file_sha256, content=edit.content))
            ide = CandidateWorkspaceIDE(prior_manifest, expected_version=prior_version,
                                        workspace_id=scope.workspace_id, project_id=scope.project_id)
            child = ide.apply(PatchRequest(base_version_sha256=prior_version,
                                           edits=tuple(edits))).manifest_for_persistence
            if child["workspace_sha256"] in tried_workspace_sha256 or validate_child(deepcopy(child)) is not True:
                raise ValueError("Object revision does not match the approved profile")
        except (SyntaxError, RecursionError, TypeError, ValueError):
            return {"proposal": None}
        require_active()
        return {"proposal": {"manifest": child, "next_iteration": iteration + 1,
                             "proposal_sha256": fingerprint([input_sha, child["version_sha256"]])}}

    builder = StateGraph(_RevisionState)
    builder.add_node("propose_from_scored_development", propose)
    builder.add_edge(START, "propose_from_scored_development")
    builder.add_edge("propose_from_scored_development", END)
    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": operation}}
    state = graph.get_state(config)
    if state.metadata and state.metadata.get("source") == "input":
        # A crash after the first sync checkpoint can leave START writes
        # pending. LangGraph may report no visible next node in that state,
        # even though the proposal has never run. Validate the actual stored
        # input, not only values folded from the pending START writes.
        saved = checkpointer.get_tuple(state.config)
        raw_input = saved.checkpoint.get("channel_values", {}).get(START) if saved else None
        if (state.metadata.get("step") != -1 or raw_input != {"input_sha256": input_sha}
                or state.values not in ({}, {"input_sha256": input_sha})):
            raise ValueError("Object revision checkpoint inputs changed")
        # Resume the current thread, not a historical checkpoint ID.
        # The proposal node still rechecks the input pin and active lease.
        completed = graph.invoke(None, {**config, "max_concurrency": 3}, durability="sync")
    else:
        if state.metadata and state.values.get("input_sha256") != input_sha:
            raise ValueError("Object revision checkpoint inputs changed")
        completed = invoke_or_resume(graph, config, {"input_sha256": input_sha})
    require_active()
    if completed.get("input_sha256") != input_sha:
        raise ValueError("Object revision checkpoint inputs changed")
    if not completed.get("proposal"):
        return None
    proposal = ObjectResearchRevision(**completed["proposal"])
    manifest = proposal.manifest
    ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest["version_sha256"])
    if (proposal.next_iteration != iteration + 1 or manifest["parent_sha256"] != prior_version
            or proposal.proposal_sha256 != fingerprint([input_sha, manifest["version_sha256"]])):
        raise ValueError("Object revision checkpoint proposal no longer matches the pinned parent")
    # A completed checkpoint is not continued authorization. Recheck the
    # current scoped profile before returning a replayed unmeasured revision.
    if state.metadata and not state.next and validate_child(deepcopy(manifest)) is not True:
        return None
    require_active()
    return proposal
