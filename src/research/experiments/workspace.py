"""Content-addressed experimental workspace source. Files are stored as data."""

from hashlib import sha256
import ntpath
from pathlib import PureWindowsPath
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from ..kernel import fingerprint
from ..kernel.contracts import Contract

FilePath = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$", max_length=160)]
Description = Annotated[str, StringConstraints(min_length=1, max_length=460, strip_whitespace=True)]
_is_reserved = getattr(ntpath, "isreserved", lambda part: PureWindowsPath(part).is_reserved())


class WorkspaceFile(Contract):
    path: FilePath
    kind: Literal["source", "test", "dependencies", "configuration", "development_data"]
    content: Annotated[str, StringConstraints(min_length=1, max_length=6000)]


class ExperimentalWorkspace(Contract):
    entrypoint: FilePath
    files: Annotated[list[WorkspaceFile], Field(min_length=1, max_length=12)]
    metric: Description
    baseline: Description
    acceptance_criterion: Description
    representative_inputs: Description

    @model_validator(mode="after")
    def files_are_portable_and_bounded(self):
        paths = set()
        size = 0
        for file in self.files:
            parts = file.path.lower().split("/")
            if any(part.endswith(".") or _is_reserved(part) for part in parts):
                raise ValueError("Workspace paths must be portable across supported platforms.")
            path = "/".join(parts)
            if path in paths or any(path.startswith(existing + "/") or existing.startswith(path + "/") for existing in paths):
                raise ValueError("Workspace paths must be unique and cannot also be directories.")
            paths.add(path)
            size += len(file.content.encode("utf-8"))
            if "\x00" in file.content:
                raise ValueError("Workspace files must contain text without NUL bytes.")
        if size > 24_000:
            raise ValueError("Workspace content exceeds its byte limit.")
        if not any(file.path == self.entrypoint and file.kind == "source" for file in self.files):
            raise ValueError("The entrypoint must match a source file in this workspace.")
        return self

    def manifest(self, parent_sha256=None):
        files = [file.model_dump() | {"sha256": sha256(file.content.encode("utf-8")).hexdigest()}
                 for file in sorted(self.files, key=lambda item: item.path)]
        content = {"format_version": 1, "entrypoint": self.entrypoint, "files": files,
                   "design": self.model_dump(exclude={"entrypoint", "files"})}
        return content | {"parent_sha256": parent_sha256, "workspace_sha256": fingerprint(content),
                          "version_sha256": fingerprint([parent_sha256, content]),
                          "execution_status": "awaiting_isolated_runner"}

    @classmethod
    def verify_manifest(cls, manifest: dict, *, expected_version: str) -> "ExperimentalWorkspace":
        """Validate stored source and lineage against a version pinned by the caller."""
        if type(manifest.get("format_version")) is not int:
            raise ValueError("Invalid workspace format version.")
        parent = manifest.get("parent_sha256")
        if parent is not None and (
            not isinstance(parent, str) or len(parent) != 64 or any(ch not in "0123456789abcdef" for ch in parent)
        ):
            raise ValueError("Invalid workspace parent digest.")
        files = manifest.get("files")
        design = manifest.get("design")
        if not isinstance(files, list) or not isinstance(design, dict) or any(not isinstance(file, dict) for file in files):
            raise ValueError("Invalid workspace manifest.")
        workspace = cls.model_validate({
            **design,
            "entrypoint": manifest.get("entrypoint"),
            "files": [{key: value for key, value in file.items() if key != "sha256"} for file in files],
        })
        canonical = workspace.manifest(parent)
        if canonical["version_sha256"] != expected_version or any(manifest.get(key) != canonical[key] for key in (
            "version_sha256", "workspace_sha256", "format_version", "entrypoint", "files", "design",
        )):
            raise ValueError("Workspace manifest does not match its pinned version.")
        return workspace
