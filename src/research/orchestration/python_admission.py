"""Manifest admission and a conservative, scores-only Python revision strategy."""

import ast
from copy import deepcopy
from hashlib import sha256

from ..experiments.python_workspace import build_python_workspace_packet
from ..experiments.workspace import ExperimentalWorkspace
from .restricted_revision import RestrictedRevision


def python_proposal_digest(manifest, expected_version):
    """Hash canonical guest staging under an inert input; no candidate imports or execution."""
    return sha256(build_python_workspace_packet(
        manifest, expected_version=expected_version, input_bytes=b"0\n",
    )).hexdigest()


def python_workspace_versions(study):
    manifests = study.get("experimental_workspaces")
    if not isinstance(manifests, list):
        return ()
    good, duplicates = set(), set()
    for item in manifests:
        if not isinstance(item, dict) or not isinstance(item.get("version_sha256"), str):
            continue
        version = item["version_sha256"]
        if version in good:
            duplicates.add(version)
        try:
            python_proposal_digest(item, version)
        except (TypeError, ValueError):
            continue
        good.add(version)
    return tuple(sorted(good - duplicates))


def propose_python_revision(*, baseline_manifest, baseline_version, prior_manifest, prior_version, feature_names):
    """Revise only single-comparison rule.py functions; abstain for arbitrary Python."""
    baseline = ExperimentalWorkspace.verify_manifest(baseline_manifest, expected_version=baseline_version)
    current = ExperimentalWorkspace.verify_manifest(prior_manifest, expected_version=prior_version)
    payload = current.model_dump()
    rules = [item for item in payload["files"] if item["kind"] == "source" and item["path"] == "rule.py"]
    if len(rules) != 1:
        return None
    rule = rules[0]
    try:
        tree = ast.parse(rule["content"])
    except SyntaxError:
        return None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return None
    function = tree.body[0]
    if function.decorator_list or len(function.body) != 1 or not isinstance(function.body[0], ast.Return):
        return None
    expr = function.body[0].value
    if (not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or len(expr.comparators) != 1
            or not isinstance(expr.left, ast.Name) or expr.left.id not in feature_names
            or not isinstance(expr.comparators[0], ast.Constant) or type(expr.comparators[0].value) is not int
            or not isinstance(expr.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE))):
        return None
    offset = expr.comparators[0].value
    if abs(offset) >= 10000:
        return None

    def source_set(workspace):
        return {(file.kind, file.path, file.content) for file in workspace.files}

    for delta in (1, -1):
        revised = deepcopy(payload)
        variant = deepcopy(tree)
        variant.body[0].body[0].value.comparators[0] = ast.Constant(offset + delta)
        for file in revised["files"]:
            if file["path"] == "rule.py":
                file["content"] = ast.unparse(variant) + "\n"
        child = ExperimentalWorkspace.model_validate(revised)
        if source_set(child) in (source_set(current), source_set(baseline)):
            continue
        manifest = child.manifest(parent_sha256=prior_version)
        return RestrictedRevision(manifest, 2, python_proposal_digest(manifest, manifest["version_sha256"]))
    return None

