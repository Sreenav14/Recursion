"""Derive reviewable objective requirements; static checks are not measurement."""

import ast
import sys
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


def _module_roots(workspace, kind):
    """The object loader searches the staged root and the entrypoint's directory."""
    directory = workspace.entrypoint.rpartition("/")[0]
    roots = set()
    for file in workspace.files:
        if file.kind != kind or not file.path.endswith(".py"):
            continue
        path = file.path.removesuffix(".py")
        roots.add(path.partition("/")[0])
        if directory and path.startswith(directory + "/"):
            roots.add(path[len(directory) + 1:].partition("/")[0])
    return roots


def _python_diagnostics(workspace, file, tree, *, dependency_free):
    """Inspect unconditional imports without importing the workspace or probing installed packages."""
    local = _module_roots(workspace, "source")
    tests = _module_roots(workspace, "test")
    seen = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            if node.level:
                if file.path == workspace.entrypoint:
                    yield {"code": "relative_entrypoint_import", "path": file.path, "line": node.lineno,
                           "hint": "The launcher runs this file as __main__. Import a staged module by absolute name."}
                continue
            imports = [node.module]
        elif isinstance(node, ast.Import):
            imports = [alias.name for alias in node.names]
        else:
            continue
        for name in imports:
            root = name.partition(".")[0]
            if root in seen or root in local or root in sys.stdlib_module_names:
                continue
            seen.add(root)
            if root in tests:
                code = "test_module_not_staged"
                hint = "Move required helpers into a Python source file. Tests are excluded from the runtime."
            elif dependency_free:
                code = "undeclared_python_dependency"
                hint = "Use the standard library or a staged module, or request a reviewed dependency."
            else:
                continue
            yield {"code": code, "path": file.path, "line": node.lineno, "module": root[:64], "hint": hint}


def assess_objective_workspace(*, requirements: ObjectiveRequirements | None, manifest: dict, expected_version: str,
                               approved_resource_ids: frozenset[str] = frozenset(),
                               approved_requirements: tuple[ObjectiveRequirement, ...] = (),
                               diagnostic_feedback=False):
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
    symbols, stubs = {}, set()
    # The public selector comes from the control plane. Generated requirements
    # alone cannot opt a workspace into this loader or authorize dependencies.
    python_loader = diagnostic_feedback and bool(approved_requirements)
    for file in workspace.files:
        if python_loader and file.kind != "test" and (file.kind != "source" or not file.path.endswith(".py")):
            findings.append({"code": "unsupported_python_workspace_file", "path": file.path,
                             "hint": "Stage only .py source. The approved loader supplies data and environment."})
            continue
        if not file.path.endswith(".py") or file.kind not in ("source", "test"):
            continue
        try:
            tree = ast.parse(file.content)
            if diagnostic_feedback:
                # Catch context errors that parsing alone accepts (e.g. top-level
                # return). No generated module is imported or executed.
                compile(tree, "<generated>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, OverflowError) as error:
            finding = {"code": "python_syntax_invalid", "path": file.path}
            if diagnostic_feedback:
                finding.update({"reason": type(error).__name__,
                                "hint": "Correct the syntax or invalid statement placement in this file."})
                if isinstance(error, SyntaxError):
                    finding.update({"line": error.lineno, "column": error.offset})
            findings.append(finding)
            continue
        if python_loader and file.kind == "source":
            findings.extend(_python_diagnostics(workspace, file, tree,
                                                dependency_free=bool(requirements.no_dependency_reason)))
        definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        symbols[file.path] = {node.name for node in tree.body if isinstance(node, definitions)}
        if diagnostic_feedback:
            for node in tree.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                body = node.body[1:] if ast.get_docstring(node) is not None else node.body
                if len(body) == 1 and isinstance(body[0], ast.Raise):
                    exc = body[0].exc
                    target = exc.func if isinstance(exc, ast.Call) else exc
                    if isinstance(target, ast.Name) and target.id == "NotImplementedError":
                        stubs.add((file.path, node.name))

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
            finding = {"code": "declared_symbol_missing", "id": requirement.id, "path": path}
            if diagnostic_feedback:
                finding.update({"symbol": requirement.symbol, "hint": "Define the required top-level symbol."})
            findings.append(finding)
        elif (path, requirement.symbol) in stubs:
            findings.append({"code": "required_function_unimplemented", "id": requirement.id,
                             "path": path, "symbol": requirement.symbol,
                             "hint": "Replace the unconditional NotImplementedError with the required implementation."})
        if (requirement.category in _RESOURCE_CATEGORIES and requirement.id not in approved_resource_ids
                and requirement.id not in bound_ids):
            missing.append({"id": requirement.id, "category": requirement.category,
                            "expectation": requirement.expectation})

    # Keep feedback bounded even if a generated file contains thousands of imports.
    if diagnostic_feedback and len(findings) > 12:
        findings = [*findings[:12], {"code": "additional_findings", "count": len(findings) - 12}]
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
