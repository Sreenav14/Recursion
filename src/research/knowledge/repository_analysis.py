"""Rank source anchors and propose the static dependency slice for an objective."""

import re
from collections import defaultdict, deque
from pathlib import PurePosixPath

from ..kernel.research_contracts import SourcePath

_STOP = {"a", "an", "and", "as", "at", "by", "code", "for", "from", "in", "improve", "is", "it",
         "of", "on", "or", "reduce", "repository", "the", "this", "to", "with", "without"}
MAX_REVIEW_PATHS = 40
_MANIFESTS = {"pyproject.toml", "uv.lock", "poetry.lock", "pdm.lock", "setup.py", "setup.cfg", "requirements.txt"}


def _terms(text):
    fragments = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"[a-z0-9]+", fragments.casefold())) - _STOP


def _is_test(path):
    file = PurePosixPath(path)
    return any(part in {"tests", "test"} for part in file.parts[:-1]) or file.stem.startswith("test_")


def _module_index(files):
    modules = defaultdict(set)
    for path in files:
        p = PurePosixPath(path)
        parts = p.with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for i in range(len(parts)):
            modules[".".join(parts[i:])].add(path)
    return modules


def _import_targets(path, evidence, modules, files):
    targets, unresolved = set(), set()
    parent = PurePosixPath(path).parts[:-1]
    for level, name, children in evidence["imports"]:
        if level and level > len(parent):
            unresolved.add("relative import")
            continue
        if level:
            prefix = ".".join((*parent[:len(parent) + 1 - level], name)).strip(".")
        else:
            prefix = name
        names = [prefix, *[".".join(filter(None, (prefix, child))) for child in children]]
        found = False
        for module in filter(None, names):
            if level:
                rel = module.replace(".", "/")
                matches = {candidate for candidate in (rel + ".py", rel + "/__init__.py") if candidate in files}
            else:
                matches = modules.get(module, set())
            if len(matches) == 1:
                targets.update(matches)
                found = True
            elif len(matches) > 1:
                unresolved.add(f"{module} (ambiguous)")
        if not found:
            unresolved.add(prefix or "relative import")
    return sorted(targets - {path}), unresolved


def propose_scope(objective: str, manifest: dict) -> tuple[list[SourcePath], list[str], str | None]:
    files = {item["path"]: item["python"] for item in manifest["files"] if "python" in item}
    terms = _terms(objective)
    ranked = []
    for path, evidence in files.items():
        if _is_test(path):
            continue
        matched = terms & _terms(path)
        hits = [(len(terms & _terms(symbol)), line) for symbol, line in evidence["symbols"]]
        best, line = max(hits, key=lambda score: (score[0], -score[1]), default=(0, 1))
        if matched or best:
            ranked.append((-(len(matched) + best), path, line if best else None))
    if not ranked:
        return [], ["No Python source anchor matched this objective in the inspected snapshot."], None

    _, entry, line = min(ranked)
    modules = _module_index(files)
    deps = {path: _import_targets(path, evidence, modules, files) for path, evidence in files.items()}
    queue = deque([(entry, "Objective match", line)])
    selected = {}
    unresolved = set()
    dynamic = False
    tests_added = False
    while queue or not tests_added:
        if not queue:
            tests_added = True
            queue.extend((path, "Test importing the proposed slice", None)
                         for path, (targets, _) in sorted(deps.items())
                         if _is_test(path) and selected.keys() & set(targets))
            if not queue:
                break
        path, reason, anchor = queue.popleft()
        if path in selected:
            continue
        if len(selected) == MAX_REVIEW_PATHS:
            return [], ["The discovered dependency slice exceeds the review limit. Narrow the objective."], None
        selected[path] = SourcePath(path=path, reason=reason, line=anchor)
        targets, missing = deps[path]
        dynamic |= files[path]["unmodeled"]
        unresolved.update(missing)
        queue.extend((target, f"Static dependency of {path}", None) for target in targets if target not in selected)
    findings = ["This is a proposed static slice. Runtime behavior and baseline equivalence require verification.",
                f"{len(selected)} of {len(manifest['files'])} snapshot files are in the proposed source slice."]
    manifests = sorted(item["path"] for item in manifest["files"]
                       if PurePosixPath(item["path"]).name in _MANIFESTS)
    if manifests:
        findings.append("Review dependency manifests before building the harness: " + ", ".join(manifests[:8]) + ".")
    if unresolved:
        findings.append("Imports outside the resolved slice: " + ", ".join(sorted(unresolved)[:12]) + ".")
    if dynamic:
        findings.append("Dynamic calls or analysis limits in this slice require manual dependency review.")
    if any(item["path"].endswith(".py") and "python" not in item for item in manifest["files"]):
        findings.append("Some Python files could not be analyzed within the parser or size limits.")
    if not any(_is_test(path) for path in selected):
        findings.append("No Python tests directly importing the proposed slice were found.")
    hypothesis = (f"The objective may be testable at {entry} with its identified dependency slice. "
                  "Compare the original path and the extracted baseline on the same inputs before testing a change.")
    return list(selected.values()), findings, hypothesis


def review_dependencies(manifest: dict, paths: set[str]) -> dict:
    """Find concrete gaps in a pinned proposed scope without loading source code."""
    files = {item["path"]: item["python"] for item in manifest["files"] if "python" in item}
    modules = _module_index(files)
    selected = paths & files.keys()
    imports = []
    dynamic = []
    for path in sorted(selected):
        targets, unresolved = _import_targets(path, files[path], modules, files)
        if unresolved or set(targets) - paths:
            imports.append({"path": path, "unresolved": sorted(unresolved)[:12],
                            "outside_scope": sorted(set(targets) - paths)[:12]})
        if files[path]["unmodeled"]:
            dynamic.append(path)
    callers = []
    for path, evidence in sorted(files.items()):
        if selected and path not in selected:
            targets, _ = _import_targets(path, evidence, modules, files)
            if selected.intersection(targets):
                callers.append(path)
    ancestors = {parent for path in selected for parent in PurePosixPath(path).parents}
    manifests = sorted(item["path"] for item in manifest["files"]
                       if PurePosixPath(item["path"]).name in _MANIFESTS
                       and PurePosixPath(item["path"]).parent in ancestors)
    return {"imports": imports[:12], "dynamic_paths": dynamic[:12], "external_callers": callers[:12],
            "unparsed_paths": sorted(path for path in paths if path not in files)[:12],
            "scoped_tests": sorted(path for path in selected if _is_test(path))[:12],
            "dependency_manifests": manifests[:12]}


def trace_callers(manifest: dict, paths: set[str]) -> list[dict]:
    """Trace up to two import edges from reviewed files, including test helpers."""
    files = {item["path"]: item["python"] for item in manifest["files"] if "python" in item}
    modules = _module_index(files)
    reverse = defaultdict(set)
    for path, evidence in files.items():
        targets, _ = _import_targets(path, evidence, modules, files)
        for target in targets:
            reverse[target].add(path)
    visited, candidates = set(paths), []
    queue = deque((path, ()) for path in sorted(paths & files.keys()))
    while queue and len(candidates) < 80:
        path, trail = queue.popleft()
        if len(trail) >= 2:
            continue
        for caller in sorted(reverse[path] - visited):
            if len(candidates) >= 80:
                break
            chain = (path, *trail)
            candidates.append({"path": caller, "imports_via": list(chain), "test": _is_test(caller)})
            visited.add(caller)
            queue.append((caller, chain))
    return candidates
