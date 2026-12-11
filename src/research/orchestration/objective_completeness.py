"""Derive reviewable objective requirements; static checks are not measurement."""

import ast
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from ..experiments.workspace import ExperimentalWorkspace, FilePath
from ..kernel import fingerprint
from ..kernel.contracts import Contract


Category = Literal["function", "dataset", "dependency", "algorithm", "evaluation", "resource", "deliverable"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,47}$")]
Symbol = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
_RESOURCE_CATEGORIES = frozenset({"dataset", "dependency", "evaluation", "resource"})
_REQUIRED_CATEGORIES = frozenset({"function", "algorithm", "evaluation", "resource", "deliverable"})


class ObjectiveRequirement(Contract):
    id: Key
    category: Category
    expectation: Short
    source_path: FilePath | None = None
    symbol: Symbol | None = None

    @model_validator(mode="after")
    def require_checkable_structure(self):
        if self.category in {"function", "algorithm", "deliverable"} and self.source_path is None:
            raise ValueError("A function, algorithm, or deliverable needs a reviewable workspace file")
        if self.symbol is not None and not (self.source_path and self.source_path.endswith(".py")):
            raise ValueError("A named Python symbol needs a Python source file")
        return self


class ObjectiveEvaluationDesign(Contract):
    metric: Short
    baseline: Short
    workload: Short
    direction: Literal["higher", "lower", "exact"]
    acceptance: Short


class ObjectiveRequirements(Contract):
    requirements: Annotated[list[ObjectiveRequirement], Field(min_length=5, max_length=18)]
    evaluation: ObjectiveEvaluationDesign
    no_dataset_reason: Short | None = None
    no_dependency_reason: Short | None = None

    @model_validator(mode="after")
    def cover_required_categories(self):
        ids = [entry.id for entry in self.requirements]
        categories = {entry.category for entry in self.requirements}
        if len(set(ids)) != len(ids):
            raise ValueError("Objective requirement IDs must be unique")
        if not _REQUIRED_CATEGORIES <= categories:
            raise ValueError("Missing objective functional, algorithm, evaluation, resource, or deliverable coverage")
        for category, reason in (("dataset", self.no_dataset_reason), ("dependency", self.no_dependency_reason)):
            if (category in categories) == (reason is not None):
                raise ValueError(f"Declare {category} requirements or why none are required")
        return self


def objective_requirements_receipt(requirements: ObjectiveRequirements):
    payload = requirements.model_dump(mode="json")
    return {"requirements": payload, "requirements_sha256": fingerprint(payload)}


def approved_python_resource_requirements(selector: dict | None) -> tuple[ObjectiveRequirement, ...]:
    """Translate only the control plane's public package selector into verifiable requirements."""
    if selector is None:
        return ()
    from ..evaluation.python_contract_proposal import PythonEvaluationProposal

    proposal = PythonEvaluationProposal.model_validate({**selector, "workload": "Approved development workload"})
    metric = proposal.metric if proposal.k is None else f"{proposal.metric}@{proposal.k}"
    return (
        ObjectiveRequirement(id="approved-dataset", category="dataset", expectation=proposal.dataset),
        ObjectiveRequirement(id="approved-evaluation", category="evaluation", expectation=(
            f"{metric}; baseline={proposal.reference_baseline}; minimum_improvement={proposal.minimum_improvement}")),
        ObjectiveRequirement(id="approved-resources", category="resource", expectation=proposal.resource_profile),
    )


def assess_objective_workspace(*, requirements: ObjectiveRequirements | None, manifest: dict, expected_version: str,
                               approved_resource_ids: frozenset[str] = frozenset(),
                               approved_requirements: tuple[ObjectiveRequirement, ...] = ()):
    """Check inspectable structure and external prerequisite coverage, never run code.

    Approved IDs and requirements must come from scoped authorization, not
    generated text. Structural success is not proof of the algorithm, efficacy, resources,
    isolation or measured improvement.
    """
    if requirements is None:
        return {"status": "blocked", "next_action": "investigate", "findings": [
            {"code": "objective_requirements_missing"},
        ], "missing_resources": []}
    evidence = objective_requirements_receipt(requirements)
    findings = []
    missing = []
    try:
        workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    except (AttributeError, TypeError, ValueError):
        return {"status": "blocked", "next_action": "revise_workspace", "findings": [
            {"code": "manifest_not_pinned"},
        ], "missing_resources": [], "requirements_sha256": evidence["requirements_sha256"]}
    files = {file.path: file for file in workspace.files}
    symbols = {}
    for file in workspace.files:
        if not file.path.endswith(".py") or file.kind not in ("source", "test"):
            continue
        try:
            tree = ast.parse(file.content)
        except (SyntaxError, ValueError, RecursionError):
            findings.append({"code": "python_syntax_invalid", "path": file.path})
            continue
        definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        symbols[file.path] = {node.name for node in tree.body if isinstance(node, definitions)}

    declared = {(item.id, item.category, item.expectation) for item in requirements.requirements}
    bound_ids = {item.id for item in approved_requirements}
    for binding in approved_requirements:
        if (binding.id, binding.category, binding.expectation) not in declared:
            missing.append(binding.model_dump(include={"id", "category", "expectation"}))
    for requirement in requirements.requirements:
        path = requirement.source_path
        if path is not None and (path not in files or (
                requirement.category in ("function", "algorithm") and files[path].kind != "source")):
            findings.append({"code": "required_workspace_file_missing", "id": requirement.id, "path": path})
        elif requirement.symbol is not None and requirement.symbol not in symbols.get(path, ()):
            findings.append({"code": "declared_symbol_missing", "id": requirement.id, "path": path})
        if (requirement.category in _RESOURCE_CATEGORIES and requirement.id not in approved_resource_ids
                and requirement.id not in bound_ids):
            missing.append({"id": requirement.id, "category": requirement.category,
                            "expectation": requirement.expectation})

    return {
        "status": "blocked" if findings or missing else "ready_for_admission_review",
        "next_action": "revise_workspace" if findings else "request_resources" if missing else "review_admission",
        "structural_check": "not_passed" if findings else "passed",
        "findings": findings, "missing_resources": missing, "requirements_sha256": evidence["requirements_sha256"],
        "semantics_verified": False, "independent_evaluation_measured": False,
    }


def execution_pair_has_complete_structure(evidence, versions, *, require_receipt=False):
    """Legacy studies were never opted in; strict studies require exact checked versions."""
    if not isinstance(evidence, dict) or "objective_completeness" not in evidence:
        return not require_receipt
    receipt = evidence["objective_completeness"]
    if not isinstance(receipt, dict) or receipt.get("version") != 1 or not isinstance(receipt.get("workspaces"), list):
        return False
    checked = {}
    for item in receipt["workspaces"]:
        if not isinstance(item, dict) or not isinstance(item.get("workspace_version_sha256"), str):
            return False
        digest = item["workspace_version_sha256"]
        if digest in checked:
            return False
        checked[digest] = item.get("status")
    return all(checked.get(v) == "ready_for_admission_review" for v in versions)
