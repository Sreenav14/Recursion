"""Coordinate bounded static review of a version-pinned repository manifest."""

import inspect
import sys

from ..kernel import fingerprint
from ..kernel.research_contracts import SourcePath
from ..knowledge import repository_analysis

SPECIALISTS = {
    "dependency": "Dependency reviewer",
    "test_coverage": "Test coverage reviewer",
    "caller_impact": "Caller impact reviewer",
}


def repository_review_fingerprint():
    return fingerprint([inspect.getsource(repository_analysis), inspect.getsource(sys.modules[__name__])])


def _review_binding(manifest, expected_manifest, expected_policy):
    if fingerprint(manifest) != expected_manifest or repository_review_fingerprint() != expected_policy:
        raise ValueError("The approved static review inputs changed.")
    return {"manifest_sha256": manifest["manifest_sha256"], "analysis_sha256": expected_manifest,
            "policy_sha256": expected_policy}


def review_repository(lane, plan, manifest, expected_manifest, expected_policy):
    binding = _review_binding(manifest, expected_manifest, expected_policy)
    if lane == "investigation":
        paths, findings, _ = repository_analysis.propose_scope(plan["objective"], manifest)
        proposed = [(item.path, item.line) for item in paths]
        original = [(item["path"], item.get("line")) for item in plan["scope"]]
        adopted = plan.get("adopted_specialist_sha256") and proposed and set(proposed).issubset(original)
        observation = ("Reproduced the original source anchors and retained the adopted test links." if adopted
                       else "The proposed source anchors were reproduced from the pinned index." if proposed and proposed == original
                       else "The static review found different scope evidence. Review the objective before selecting an experiment."
                       if proposed else "The index did not identify a Python source anchor for this objective.")
        selected = {item["path"] for item in plan["scope"]}
        proposed_inputs = [{"path": item["path"], "sha256": item["sha256"]}
                           for item in manifest["files"] if item["path"] in selected]
        return binding | {"observation": observation, "findings": findings,
                          "source_paths": [item.path for item in paths], "proposed_inputs": proposed_inputs}

    if lane != "experiment":
        raise ValueError("Unknown repository review lane.")
    paths = {item["path"] for item in plan["scope"]}
    gaps = repository_analysis.review_dependencies(manifest, paths)
    specialists = []
    dependency_paths = sorted(set(gaps["dynamic_paths"]) | set(gaps["unparsed_paths"]) |
                              {item["path"] for item in gaps["imports"]})[:12]
    if dependency_paths:
        specialists.append({"kind": "dependency", "role": SPECIALISTS["dependency"], "paths": dependency_paths,
                            "finding": "These files have an unresolved import, a dynamic call, or missing parse evidence."})
    if paths and not gaps["scoped_tests"]:
        specialists.append({"kind": "test_coverage", "role": SPECIALISTS["test_coverage"], "paths": sorted(paths)[:12],
                            "finding": "No Python test files were included in the proposed scope."})
    if gaps["external_callers"]:
        specialists.append({"kind": "caller_impact", "role": SPECIALISTS["caller_impact"], "paths": gaps["external_callers"],
                            "finding": "These files outside the proposed scope statically import files in the scope."})
    for assignment in specialists:
        assignment["task_id"] = _task_id(plan, binding, assignment["kind"])
    return binding | {"status": "static_review_complete", "observation": "Reviewed imports and callers from the pinned index.",
                      "scope_count": len(paths), "gaps": gaps, "specialists": specialists,
                      "limitation": "Static analysis did not establish runtime behavior or verify a patch."}


def _task_id(plan, binding, kind):
    return fingerprint([plan["id"], binding, kind])


def follow_up_repository(plan, manifest, expected_manifest, expected_policy, dependency_review, expected_review):
    binding = _review_binding(manifest, expected_manifest, expected_policy)
    if (not isinstance(dependency_review, dict) or fingerprint(dependency_review) != expected_review
            or dependency_review.get("status") != "static_review_complete"
            or any(dependency_review.get(key) != value for key, value in binding.items())):
        raise ValueError("The specialist assignments are not bound to the completed dependency review.")
    paths = {item["path"] for item in plan["scope"]}
    gaps = dependency_review["gaps"]
    files = {item["path"]: item for item in manifest["files"]}
    callers = repository_analysis.trace_callers(manifest, paths)
    results = []
    seen = set()
    for assignment in dependency_review["specialists"]:
        kind = assignment["kind"]
        if kind not in SPECIALISTS or kind in seen or assignment["task_id"] != _task_id(plan, binding, kind):
            raise ValueError("The dependency review contains an unsupported specialist assignment.")
        seen.add(kind)
        if kind == "test_coverage":
            traces = [item for item in callers if item["test"]][:12]
            summary = ("Located tests outside the original scope through static imports." if traces
                       else "No Python test reached the scope within two static import edges.")
            checks = {"import_traces": traces}
        elif kind == "caller_impact":
            traces = [item for item in callers if not item["test"]][:12]
            summary = f"Traced {len(traces)} importing source files outside the proposed scope."
            checks = {"import_traces": traces}
        else:
            traces = []
            summary = "Identified the import, dynamic call, and parse gaps to resolve before execution."
            checks = {"unresolved_imports": gaps["imports"], "dynamic_paths": gaps["dynamic_paths"],
                      "unparsed_paths": gaps["unparsed_paths"], "dependency_manifests": gaps["dependency_manifests"]}
        evidence_paths = sorted(set(assignment["paths"]) | {item["path"] for item in traces} |
                                {path for item in traces for path in item["imports_via"]})
        results.append({"task_id": assignment["task_id"], "kind": kind,
                        "role": SPECIALISTS[kind], "trigger": assignment["finding"], "summary": summary,
                        "checks": checks,
                        "references": [{"path": path, "sha256": files[path]["sha256"]} for path in evidence_paths]})
    return binding | {"dependency_review_sha256": expected_review, "observation": "Specialist follow-up completed.",
                      "specialists": results}


def adopt_test_scope(paths, manifest, receipt):
    if receipt.get("analysis_sha256") != fingerprint(manifest):
        raise ValueError("The specialist evidence belongs to a different source index.")
    hashes = {item["path"]: item["sha256"] for item in manifest["files"]}
    selected = {item.path for item in paths}
    added = {}
    for result in receipt.get("specialists", []):
        if result.get("kind") != "test_coverage":
            continue
        references = {item["path"]: item["sha256"] for item in result["references"]}
        for trace in result["checks"]["import_traces"]:
            if not trace["test"] or not trace["imports_via"] or trace["imports_via"][-1] not in selected:
                continue
            for path in (trace["path"], *trace["imports_via"]):
                expected_hash = references.get(path)
                if expected_hash is None or hashes.get(path) != expected_hash:
                    raise ValueError("A specialist source reference did not match the selected snapshot.")
                if path not in selected:
                    added[path] = SourcePath(path=path, reason="Static test import evidence from the prior specialist review")
    if not added:
        raise ValueError("No additional tests or import links are available for this scope.")
    if len(paths) + len(added) > repository_analysis.MAX_REVIEW_PATHS:
        raise ValueError("The suggested test scope exceeds the review limit.")
    return [*paths, *added.values()]
