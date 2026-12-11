"""Manifest-scoped candidate editing and guest development plans.

Construct only from authorized project records and an exact approved version.
Account for tool calls in the orchestrator. This module never opens a path,
invokes a process, or admits a guest job. A plan is not an execution grant.
"""

from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from ..kernel.contracts import Contract
from .research_environment import ExecutionBudget, ResearchEnvironment, ResearchResourceBudget
from .workspace import ExperimentalWorkspace, FilePath, WorkspaceFile

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Code = Annotated[str, StringConstraints(min_length=1, max_length=6000)]
PythonKind = Literal["source", "test"]
GuestOperation = Literal["python_syntax", "python_development_tests"]
_READABLE = frozenset({"source", "test"})
_MAX_TEXT_PAGE = 2048
_MAX_DIFF_CHARS = 8192
_MAX_SEARCH_HITS = 20
_MAX_SEARCH_QUERY = 128


def _is_python(file: WorkspaceFile) -> bool:
    return file.kind in _READABLE and file.path.endswith(".py")


def _content_digest(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


class FileEdit(Contract):
    """Optimistic full-file replacement, creation or deletion, not a shell patch."""
    path: FilePath
    old_sha256: Digest | None
    content: Code | None
    kind: PythonKind | None = None

    @model_validator(mode="after")
    def valid_operation(self):
        if self.old_sha256 is None and (self.content is None or self.kind is None):
            raise ValueError("A new file requires Python content and a source or test kind")
        if self.old_sha256 is not None and self.kind is not None:
            raise ValueError("Existing files cannot change kind")
        if not self.path.endswith(".py"):
            raise ValueError("Only Python source or development tests are editable")
        return self


class PatchRequest(Contract):
    base_version_sha256: Digest
    edits: Annotated[tuple[FileEdit, ...], Field(min_length=1, max_length=12)]


class GuestCheckRequest(Contract):
    version_sha256: Digest
    operation: GuestOperation
    paths: Annotated[tuple[FilePath, ...], Field(max_length=12)] = ()


@dataclass(frozen=True, slots=True)
class GuestCheckPlan:
    workspace_id: UUID
    project_id: UUID
    version_sha256: str
    environment_sha256: str
    image_digest: str
    operation: GuestOperation
    paths: tuple[str, ...]
    resources: ExecutionBudget | ResearchResourceBudget
    # Do not make private evaluator data available to development checks.
    input_policy: Literal["workspace_only"] = "workspace_only"


@dataclass(frozen=True, slots=True)
class WorkspaceEditResult:
    """Keep the complete manifest on the trusted persistence side of the tool."""
    manifest_for_persistence: dict
    agent_response: dict


class CandidateWorkspaceIDE:
    """Tools operate on a single immutable version in a trusted project scope."""

    def __init__(self, manifest: dict, *, expected_version: str, workspace_id: UUID, project_id: UUID):
        if type(workspace_id) is not UUID or type(project_id) is not UUID or not workspace_id.int or not project_id.int:
            raise ValueError("An explicit project scope is required")
        model = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
        self._files = {file.path: file for file in model.files}
        self._design = model.model_dump(exclude={"files"})
        self._version = expected_version
        self._scope = (workspace_id, project_id)

    def _require_version(self, version: str) -> None:
        if version != self._version:
            raise PermissionError("Candidate version is stale or outside the tool scope")

    def _python_file(self, path: str) -> WorkspaceFile:
        file = self._files.get(path)
        if file is None or not _is_python(file):
            raise LookupError("No permitted Python source or development test at that path")
        return file

    def read(self, *, version: str, path: str, offset: int = 0, length: int = 1024) -> dict:
        """Read a bounded character window from the exact case-sensitive path."""
        self._require_version(version)
        if type(offset) is not int or offset < 0 or type(length) is not int or not 1 <= length <= _MAX_TEXT_PAGE:
            raise ValueError("Invalid workspace read window")
        file = self._python_file(path)
        if offset > len(file.content):
            raise ValueError("Offset is past the source file")
        page = file.content[offset:offset + length]
        next_offset = offset + len(page)
        return {"version_sha256": self._version, "path": path, "sha256": _content_digest(file.content),
                "offset": offset, "content": page, "next_offset": next_offset if next_offset < len(file.content) else None}

    def search(self, *, version: str, query: str, limit: int = _MAX_SEARCH_HITS) -> dict:
        """Case-sensitive literal matching; no regex or filesystem traversal."""
        self._require_version(version)
        if (type(query) is not str or not 1 <= len(query) <= _MAX_SEARCH_QUERY
                or not query.isprintable() or not query.strip()
                or type(limit) is not int or not 1 <= limit <= _MAX_SEARCH_HITS):
            raise ValueError("Invalid workspace search")
        hits = []
        for path, file in sorted(self._files.items()):
            if not _is_python(file):
                continue
            for number, line in enumerate(file.content.splitlines(), start=1):
                offset = line.find(query)
                if offset >= 0:
                    if len(hits) == limit:
                        return {"version_sha256": self._version, "hits": hits, "truncated": True}
                    start = max(0, offset - 60)
                    hits.append({"path": path, "line": number, "column": offset + 1,
                                 "snippet": line[start: start + 220]})
        return {"version_sha256": self._version, "hits": hits, "truncated": False}

    def apply(self, patch: PatchRequest) -> WorkspaceEditResult:
        """Build a validated child manifest; the orchestrator must persist/admit it."""
        self._require_version(patch.base_version_sha256)
        if len({edit.path.casefold() for edit in patch.edits}) != len(patch.edits):
            raise ValueError("Repeated edit path")
        updated = self._files.copy()
        for edit in patch.edits:
            old = updated.get(edit.path)
            if edit.old_sha256 is None:
                if old is not None:
                    raise ValueError("Creation would replace an existing workspace file")
                assert edit.kind is not None and edit.content is not None  # Validated creation.
                updated[edit.path] = WorkspaceFile(path=edit.path, kind=edit.kind, content=edit.content)
            else:
                old = self._python_file(edit.path)
                if _content_digest(old.content) != edit.old_sha256:
                    raise ValueError("Workspace file digest changed")
                if edit.content is None:
                    del updated[edit.path]
                else:
                    updated[edit.path] = WorkspaceFile(path=old.path, kind=old.kind, content=edit.content)
        child = ExperimentalWorkspace.model_validate(self._design | {"files": list(updated.values())})
        if updated == self._files:
            raise ValueError("Patch does not modify the workspace")
        manifest = child.manifest(parent_sha256=self._version)
        version = manifest["version_sha256"]
        return WorkspaceEditResult(manifest, {"version_sha256": version, "parent_version_sha256": self._version,
                                               "diff": self.diff(manifest, expected_child_version=version)})

    def diff(self, child_manifest: dict, *, expected_child_version: str) -> dict:
        """Compare a caller-authorized direct descendant, excluding non-source data."""
        child = ExperimentalWorkspace.verify_manifest(child_manifest, expected_version=expected_child_version)
        if child_manifest.get("parent_sha256") != self._version:
            raise PermissionError("Diff target is not a direct child of this workspace")
        before = {path: file for path, file in self._files.items() if _is_python(file)}
        after = {file.path: file for file in child.files if _is_python(file)}
        chunks, count = [], 0
        for path in sorted(before.keys() | after.keys()):
            old, new = before.get(path), after.get(path)
            old_lines = old.content.splitlines(keepends=True) if old else []
            new_lines = new.content.splitlines(keepends=True) if new else []
            for line in unified_diff(old_lines, new_lines, fromfile=f"a/{path}" if old else "/dev/null",
                                     tofile=f"b/{path}" if new else "/dev/null"):
                if not line.endswith("\n"):
                    line += "\n"
                if count + len(line) > _MAX_DIFF_CHARS:
                    chunks.append(line[:_MAX_DIFF_CHARS - count])
                    return {"text": "".join(chunks), "truncated": True}
                chunks.append(line)
                count += len(line)
        return {"text": "".join(chunks), "truncated": False}

    def guest_plan(self, request: GuestCheckRequest, *, environment: ResearchEnvironment,
                   approved_environment_sha256: str) -> GuestCheckPlan:
        self._require_version(request.version_sha256)
        if ((environment.workspace_id, environment.project_id) != self._scope
                or environment.environment_sha256 != approved_environment_sha256):
            raise PermissionError("Guest check environment does not match approved scope and version")
        kind = "test" if request.operation == "python_development_tests" else None
        paths = request.paths or tuple(path for path, file in sorted(self._files.items())
                                       if _is_python(file) and (kind is None or file.kind == kind))
        if not paths or len(set(paths)) != len(paths):
            raise ValueError("Select unique permitted files for the guest check")
        selected = tuple(self._python_file(path) for path in paths)
        if kind is not None and any(file.kind != kind for file in selected):
            raise ValueError("Development testing can select only workspace test files")
        return GuestCheckPlan(*self._scope, self._version, approved_environment_sha256, environment.image_digest,
                              request.operation, paths, environment.resources)
