from __future__ import annotations

"""Immutable operating-system and toolchain pins, independent of experiments."""

import json
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from ..kernel import Scope, fingerprint
from ..kernel.contracts import Contract
from .research_environment import WheelPin, _IMAGE

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Version = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")]
ByteCount = Annotated[int, Field(ge=0, le=8 * 1024**3)]
Language = Literal["python", "java", "node"]
Capability = Literal["run", "compile", "test", "diagnose", "filesystem"]
MAX_PILOT_STORAGE = 8 * 1024**3


class RuntimeDependency(Contract):
    name: Slug
    version: Version
    filename: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,239}$")]
    sha256: Digest
    requires: tuple[Slug, ...] = Field(default=(), max_length=64)


class RuntimeManifest(Contract):
    """Identifies software bytes; no resources, data, evaluator or credentials."""
    schema_version: Literal[1] = 1
    image_ref: Annotated[str, StringConstraints(max_length=240)]
    language: Language
    version: Version
    platform: Literal["linux/amd64"]
    adapter: Slug
    abi: Version
    capabilities: tuple[Capability, ...] = Field(min_length=1, max_length=5)
    dependency_roots: tuple[Slug, ...] = Field(default=(), max_length=64)
    dependencies: tuple[RuntimeDependency, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def validate_runtime(self):
        if not _IMAGE.fullmatch(self.image_ref):
            raise ValueError("An exact OCI digest is required")
        if (len(set(self.capabilities)) != len(self.capabilities)
                or len(set(self.dependency_roots)) != len(self.dependency_roots)):
            raise ValueError("Runtime manifests require unique declarations")
        inventory = {d.name: d for d in self.dependencies}
        if len(inventory) != len(self.dependencies):
            raise ValueError("Duplicate dependency")
        required, pending = set(), list(self.dependency_roots)
        while pending:
            name = pending.pop()
            if name in required:
                continue
            if name not in inventory:
                raise ValueError("Dependency closure is incomplete")
            required.add(name)
            pending.extend(inventory[name].requires)
        if required != inventory.keys():
            raise ValueError("Manifest includes undeclared dependencies")
        if self.language == "python":
            for d in self.dependencies:
                WheelPin(d.name, d.version, d.filename, d.sha256, d.requires)
        return self

    @property
    def image_digest(self):
        return self.image_ref.rsplit("@", 1)[1]

    @property
    def canonical(self):
        data = self.model_dump(mode="json")
        for name in ("capabilities", "dependency_roots"):
            data[name].sort()
        data["dependencies"].sort(key=lambda d: d["name"])
        for d in data["dependencies"]:
            d["requires"].sort()
        return data

    @property
    def digest(self):
        return fingerprint(self.canonical)


class RuntimeRequest(Contract):
    """A typed demand, never approval to prepare or execute."""
    language: Language
    version: Version
    abi: Version
    platform: Literal["linux/amd64"]
    capabilities: tuple[Capability, ...] = Field(min_length=1, max_length=5)
    dependencies: tuple[RuntimeDependency, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def verify_request(self):
        names = {lock.name for lock in self.dependencies}
        if len(names) != len(self.dependencies) or len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("Runtime request capabilities and dependency locks must be unique")
        for lock in self.dependencies:
            if len(set(lock.requires)) != len(lock.requires) or not set(lock.requires) <= names:
                raise ValueError("Requested dependency lock closure is incomplete or ambiguous")
            if self.language == "python":
                WheelPin(lock.name, lock.version, lock.filename, lock.sha256, lock.requires)
        return self


class PreparationPin(Contract):
    """Reserved contract for a future preparer; phase 1 executes no builds."""
    base_image_ref: Annotated[str, StringConstraints(max_length=240)]
    platform: Literal["linux/amd64"]
    recipe_sha256: Digest
    lock_sha256: Digest
    compressed_bytes: ByteCount
    staging_bytes: ByteCount
    native_cache_bytes: ByteCount
    retained_bytes: ByteCount

    @model_validator(mode="after")
    def validate_quota(self):
        if not _IMAGE.fullmatch(self.base_image_ref):
            raise ValueError("Exact base image digest required")
        total = self.compressed_bytes + self.staging_bytes + self.native_cache_bytes + self.retained_bytes
        if not 0 < total <= MAX_PILOT_STORAGE:
            raise ValueError("Preparation footprint exceeds the approved pilot ceiling")
        return self

    @property
    def request_sha256(self):
        return fingerprint(self.model_dump(mode="json"))


class RuntimeCachePin(Contract):
    workspace_id: UUID
    project_id: UUID
    runtime_sha256: Digest
    image_digest: Annotated[str, StringConstraints(pattern=r"^sha256:[a-f0-9]{64}$")]
    object_version: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,160}$")]
    object_sha256: Digest
    object_bytes: Annotated[int, Field(gt=0, le=MAX_PILOT_STORAGE)]

    @property
    def object_key(self):
        return PurePosixPath("runtime-cache", str(self.workspace_id), str(self.project_id),
                             self.runtime_sha256, self.object_sha256).as_posix()


def cleanup_candidate(pin: RuntimeCachePin, scope: Scope, *, active_refs: int, revoked: bool, last_ready: bool):
    """Return an exact deletion locator only; live deletion needs a fenced service."""
    if type(active_refs) is not int or active_refs != 0 or revoked is not True or last_ready is not False:
        return None
    if (pin.workspace_id, pin.project_id) != (scope.workspace_id, scope.project_id):
        return None
    return pin.object_key, pin.object_version


def resolve_runtime(request: RuntimeRequest, entries: Mapping[str, RuntimeManifest]):
    """Resolve an exact dependency set from already approved revisions only."""
    def locked(rows):
        return {d.name: (d.version, d.filename, d.sha256, frozenset(d.requires)) for d in rows}

    requested = locked(request.dependencies)
    if len(requested) != len(request.dependencies):
        raise ValueError("Conflicting dependency request")
    winners = [(key, m) for key, m in entries.items() if
               key == m.digest and (m.language, m.version, m.platform, m.abi) ==
               (request.language, request.version, request.platform, request.abi)
               and set(request.capabilities) <= set(m.capabilities)
               and locked(m.dependencies) == requested]
    if len(winners) != 1:
        return None
    return winners[0]


def manifest_bytes(manifest: RuntimeManifest):
    return json.dumps(manifest.canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

