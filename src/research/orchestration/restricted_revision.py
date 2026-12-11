"""Deterministic proposals for independently scored restricted comparisons."""

import ast
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import re

from ..evaluation.restricted_feedback import RestrictedDevelopmentResult
from ..experiments.restricted_decision import compile_guest_decision, restricted_workspace_source
from ..experiments.workspace import ExperimentalWorkspace


MAX_RESTRICTED_ITERATIONS = 16
SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class RestrictedRevision:
    manifest: dict
    next_iteration: int
    program_sha256: str


def _integer_literal(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int):
        return -node.operand.value
    return None


def _threshold_mutations(source, feature_names, iteration):
    """Yield single-unit threshold changes in stable AST order."""
    tree = ast.parse(source.strip(), mode="eval")
    comparisons = [node for node in ast.walk(tree) if isinstance(node, ast.Compare)]
    directions = (-1, 1) if iteration % 2 else (1, -1)
    for index, node in enumerate(comparisons):
        left, right = node.left, node.comparators[0]
        for literal_side, literal, feature in (("left", left, right), ("right", right, left)):
            value = _integer_literal(literal)
            if value is None or not isinstance(feature, ast.Name) or feature.id not in feature_names:
                continue
            for delta in directions:
                revised = deepcopy(tree)
                comparison = [node for node in ast.walk(revised) if isinstance(node, ast.Compare)][index]
                if literal_side == "left":
                    comparison.left = ast.Constant(value=value + delta)
                else:
                    comparison.comparators[0] = ast.Constant(value=value + delta)
                yield ast.unparse(revised)


def propose_restricted_revision(
    *, result: RestrictedDevelopmentResult, current_iteration: int, iteration_limit: int,
    remaining_proposals: int, baseline_manifest: dict, baseline_version: str,
    prior_manifest: dict, prior_version: str, feature_names: tuple[str, ...],
    tried_sources: tuple[str, ...] = (),
) -> RestrictedRevision | None:
    """Propose one unmeasured restricted revision or stop without new work.

    Caller must supply the trusted evaluator result for this exact prior
    candidate and baseline (same development cohort), and complete tried
    lineage with the current iteration budget from durable storage. Do not
    pass case-level data or holdout outcomes. This function neither admits work
    nor establishes the provenance of an aggregate on its own.
    """
    if (any(type(v) is not int for v in (current_iteration, iteration_limit, remaining_proposals))
            or not 1 <= current_iteration <= iteration_limit <= MAX_RESTRICTED_ITERATIONS
            or not 0 <= remaining_proposals <= MAX_RESTRICTED_ITERATIONS):
        raise ValueError("Invalid restricted revision budget")
    if type(result) is not RestrictedDevelopmentResult:
        raise TypeError("Expected an independently evaluated development result")
    counts = (result.cases, result.baseline_correct, result.candidate_correct)
    receipt_ids = (result.baseline_receipt_sha256, result.candidate_receipt_sha256)
    if (any(type(v) is not int for v in counts) or not 1 <= result.cases <= 200
            or not 0 <= result.baseline_correct <= result.cases
            or not 0 <= result.candidate_correct <= result.cases
            or any(not isinstance(v, str) or not SHA256.fullmatch(v) for v in receipt_ids)
            or receipt_ids[0] == receipt_ids[1]):
        raise ValueError("Invalid restricted development aggregate")
    if (result.next_step(current_iteration=current_iteration, iteration_limit=iteration_limit)
            != "propose_revision" or remaining_proposals == 0):
        return None
    if (not isinstance(tried_sources, tuple) or len(tried_sources) != current_iteration - 1
            or any(not isinstance(source, str) for source in tried_sources)):
        raise ValueError("Expected complete bounded tried-source history before the current candidate")

    baseline = restricted_workspace_source(baseline_manifest, expected_version=baseline_version)
    prior = restricted_workspace_source(prior_manifest, expected_version=prior_version)
    workspace = ExperimentalWorkspace.verify_manifest(prior_manifest, expected_version=prior_version)
    seen = {compile_guest_decision(source, feature_names) for source in (baseline, prior, *tried_sources)}
    for candidate in _threshold_mutations(prior, feature_names, current_iteration):
        try:
            program = compile_guest_decision(candidate, feature_names)
        except ValueError:
            continue
        if program in seen:
            continue
        payload = workspace.model_dump()
        for file in payload["files"]:
            if file["path"] == workspace.entrypoint:
                file["content"] = candidate
        revised = ExperimentalWorkspace.model_validate(payload).manifest(parent_sha256=prior_version)
        return RestrictedRevision(revised, current_iteration + 1, sha256(program.encode()).hexdigest())
    return None
