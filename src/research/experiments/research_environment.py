"""Immutable execution-environment pins; never resolves, installs, mounts or runs."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from uuid import UUID

from ..kernel.research_resources import MIB, MAX_OBJECT_DATASET_BYTES, ResearchResourceBudget


PROFILE = "research-environment-v1"
RESOURCE_PROFILE = "research-environment-v2"
RESOURCE_POLICY = "microsandbox-local-capacity-v1"
_DIGEST = re.compile(r"[a-f0-9]{64}")
_DIST = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_VERSION = re.compile(r"[0-9][A-Za-z0-9_.+!]*")
_WHEEL = re.compile(r"[A-Za-z0-9_!.+]+(?:-[A-Za-z0-9_!.+]+){4,5}\.whl")
_IMAGE = re.compile(
    r"(?:[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z0-9]+|localhost(?=:[0-9]))(?::[0-9]+)?/"
    r"(?:[a-z0-9]+(?:[._-][a-z0-9]+)*/)*[a-z0-9]+(?:[._-][a-z0-9]+)*@(sha256:[a-f0-9]{64})"
)
_DATASET_TYPES = frozenset({"application/json", "application/x-ndjson", "text/csv", "text/tab-separated-values"})
_DATASET_PURPOSES = frozenset({"training_features", "development_features"})


def _matches(pattern, value, limit):
    return type(value) is str and len(value) <= limit and pattern.fullmatch(value) is not None


def _require_digest(value):
    if not _matches(_DIGEST, value, 64):
        raise ValueError("Expected a lowercase SHA-256 digest")


def _require_ids(*ids):
    if any(type(value) is not UUID or value.int == 0 for value in ids):
        raise ValueError("Expected explicit nonzero UUIDs")


def _require_unique_names(names):
    if (type(names) is not tuple or len(names) > 64
            or any(not _matches(_DIST, name, 100) for name in names)
            or len(set(names)) != len(names)):
        raise ValueError("Expected unique canonical dependency names")


@dataclass(frozen=True, slots=True)
class ExecutionBudget:
    """Requested caps may be stricter, but cannot expand native provider ceilings."""

    vcpus: int = 1
    memory_bytes: int = 256 * MIB
    overlay_bytes: int = 128 * MIB
    wall_seconds: int = 40
    command_seconds: int = 4
    cpu_seconds: int = 2
    address_space_bytes: int = 128 * MIB
    open_files: int = 64
    processes: int = 32
    max_file_bytes: int = 64 * 1024
    max_input_bytes: int = 4096
    max_capture_bytes: int = 4096

    def __post_init__(self):
        limits = {
            "vcpus": 1, "memory_bytes": 256 * MIB, "overlay_bytes": 128 * MIB, "wall_seconds": 40,
            "command_seconds": 4, "cpu_seconds": 2, "address_space_bytes": 128 * MIB, "open_files": 64,
            "processes": 32, "max_file_bytes": 64 * 1024, "max_input_bytes": 4096, "max_capture_bytes": 4096,
        }
        if any(type(value := getattr(self, name)) is not int or not 1 <= value <= cap
               for name, cap in limits.items()):
            raise ValueError("Execution resource request exceeds the native provider bounds")
        if (not self.cpu_seconds <= self.command_seconds <= self.wall_seconds
                or self.address_space_bytes > self.memory_bytes or self.max_file_bytes > self.overlay_bytes):
            raise ValueError("Execution resource request has inconsistent limits")


@dataclass(frozen=True, slots=True)
class WheelPin:
    """Reviewed wheel content from the pinned image, not an install request."""

    name: str
    version: str
    filename: str
    sha256: str
    requires: tuple[str, ...] = ()

    def __post_init__(self):
        if (not _matches(_DIST, self.name, 100) or not _matches(_VERSION, self.version, 100)
                or not _matches(_WHEEL, self.filename, 240)):
            raise ValueError("Expected a canonical wheel pin")
        name, version, *_ = self.filename.split("-")
        filename_name = re.sub(r"[_.-]+", "-", name).lower()
        if filename_name != self.name or version != self.version:
            raise ValueError("Wheel filename does not match its distribution and version")
        _require_digest(self.sha256)
        _require_unique_names(self.requires)
        object.__setattr__(self, "requires", tuple(sorted(self.requires)))


@dataclass(frozen=True, slots=True)
class DatasetHandle:
    """Opaque, immutable in-scope dataset selection. No path, URL or labels."""

    workspace_id: UUID
    project_id: UUID
    dataset_id: UUID
    version_id: UUID
    content_sha256: str
    schema_sha256: str
    byte_count: int
    media_type: str
    purpose: str

    def __post_init__(self):
        self._validate(4096)

    def _validate(self, max_bytes):
        _require_ids(self.workspace_id, self.project_id, self.dataset_id, self.version_id)
        _require_digest(self.content_sha256)
        _require_digest(self.schema_sha256)
        if type(self.byte_count) is not int or not 1 <= self.byte_count <= max_bytes:
            raise ValueError("Dataset handle exceeds native input bounds")
        if type(self.media_type) is not str or self.media_type not in _DATASET_TYPES:
            raise ValueError("Unsupported dataset type")
        if type(self.purpose) is not str or self.purpose not in _DATASET_PURPOSES:
            raise ValueError("Only approved feature datasets may enter execution")

    def canonical(self):
        return {name: str(value) if isinstance(value, UUID) else value
                for name, value in asdict(self).items()}


@dataclass(frozen=True, slots=True)
class ObjectDatasetHandle(DatasetHandle):
    """Logical object identity resolved by a trusted scoped store, never guest credentials."""

    def __post_init__(self):
        self._validate(MAX_OBJECT_DATASET_BYTES)


@dataclass(frozen=True, slots=True)
class ResearchEnvironment:
    """An externally authorized, immutable reproducibility manifest.

    The caller must authenticate the origin and ensure the wheel graph matches
    the approved image inventory, datasets match returned bytes and schema,
    and requested limits are enforced before execution. A valid manifest is
    not approval, image/cache readiness, or a grant of dataset access.
    """

    workspace_id: UUID
    project_id: UUID
    image_ref: str
    resources: ExecutionBudget | ResearchResourceBudget = ExecutionBudget()
    wheel_roots: tuple[str, ...] = ()
    wheels: tuple[WheelPin, ...] = ()
    datasets: tuple[DatasetHandle | ObjectDatasetHandle, ...] = ()

    def __post_init__(self):
        _require_ids(self.workspace_id, self.project_id)
        if not _matches(_IMAGE, self.image_ref, 240):
            raise ValueError("Expected a fully qualified digest-pinned OCI image")
        if type(self.resources) not in (ExecutionBudget, ResearchResourceBudget):
            raise ValueError("Expected explicitly validated resource bounds")
        object_backed = type(self.resources) is ResearchResourceBudget
        handle_class = ObjectDatasetHandle if object_backed else DatasetHandle
        _require_unique_names(self.wheel_roots)
        if type(self.wheels) is not tuple or len(self.wheels) > 64 or any(type(wheel) is not WheelPin for wheel in self.wheels):
            raise ValueError("Expected bounded validated wheel identities")
        wheel_by_name = {wheel.name: wheel for wheel in self.wheels}
        if len(wheel_by_name) != len(self.wheels):
            raise ValueError("Duplicate wheel distribution")
        required = set()
        pending = list(self.wheel_roots)
        while pending:
            name = pending.pop()
            if name in required:
                continue
            if name not in wheel_by_name:
                raise ValueError("Missing transitive wheel pin")
            required.add(name)
            pending.extend(wheel_by_name[name].requires)
        if required != wheel_by_name.keys():
            raise ValueError("Unreferenced wheel pin")
        if (type(self.datasets) is not tuple or len(self.datasets) > 8
                or any(type(dataset) is not handle_class for dataset in self.datasets)):
            raise ValueError("Expected bounded validated dataset handles")
        if any((dataset.workspace_id, dataset.project_id) != (self.workspace_id, self.project_id)
               for dataset in self.datasets):
            raise PermissionError("Dataset handle is outside the execution scope")
        if len({dataset.dataset_id for dataset in self.datasets}) != len(self.datasets):
            raise ValueError("A dataset may only have one pinned version in this environment")
        dataset_budget = self.resources.max_dataset_bytes if object_backed else self.resources.max_input_bytes
        if sum(dataset.byte_count for dataset in self.datasets) > dataset_budget:
            raise ValueError("Pinned datasets exceed the execution input budget")
        if object_backed and any(dataset.byte_count > self.resources.max_file_bytes for dataset in self.datasets):
            raise ValueError("An object dataset exceeds the approved guest file size")
        object.__setattr__(self, "wheel_roots", tuple(sorted(self.wheel_roots)))
        object.__setattr__(self, "wheels", tuple(sorted(self.wheels, key=lambda wheel: wheel.name)))
        object.__setattr__(self, "datasets", tuple(sorted(self.datasets, key=lambda dataset: dataset.dataset_id)))

    @property
    def profile(self):
        return RESOURCE_PROFILE if type(self.resources) is ResearchResourceBudget else PROFILE

    @property
    def image_digest(self):
        return self.image_ref.rsplit("@", 1)[1]

    def _canonical(self):
        value = {
            "profile": self.profile,
            "workspace_id": str(self.workspace_id), "project_id": str(self.project_id),
            "image_ref": self.image_ref, "image_digest": self.image_digest, "network": "none",
            "platform": "linux/amd64", "resources": asdict(self.resources),
            "wheel_roots": list(self.wheel_roots), "wheels": [
                asdict(wheel) | {"requires": list(wheel.requires)} for wheel in self.wheels
            ], "datasets": [dataset.canonical() for dataset in self.datasets],
        }
        if self.profile == RESOURCE_PROFILE:
            value["resource_policy"] = RESOURCE_POLICY
        return value

    @property
    def environment_sha256(self):
        return sha256(json.dumps(self._canonical(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def provenance(self):
        return self._canonical() | {"environment_sha256": self.environment_sha256}


    @classmethod
    def verify_provenance(cls, payload, *, expected_sha256: str, workspace_id: UUID, project_id: UUID,
                          expected_profile: str = PROFILE):
        """Verify scoped provenance; legacy callers never opt into object-backed execution."""
        _require_digest(expected_sha256)
        _require_ids(workspace_id, project_id)
        if (expected_profile not in (PROFILE, RESOURCE_PROFILE)
                or type(payload) is not dict or payload.get("environment_sha256") != expected_sha256
                or payload.get("profile") != expected_profile):
            raise ValueError("Environment provenance does not match the approved pin")
        if (payload.get("workspace_id"), payload.get("project_id")) != (str(workspace_id), str(project_id)):
            raise PermissionError("Environment provenance is outside the execution scope")
        try:
            if (type(payload["wheels"]) is not list or len(payload["wheels"]) > 64
                    or type(payload["datasets"]) is not list or len(payload["datasets"]) > 8
                    or type(payload["wheel_roots"]) is not list or len(payload["wheel_roots"]) > 64):
                raise ValueError("Environment provenance collections are invalid")
            if any(type(item) is not dict or type(item.get("requires")) is not list or len(item["requires"]) > 64
                   for item in payload["wheels"]):
                raise ValueError("Environment wheel requirements are invalid")
            wheels = tuple(WheelPin(**(item | {"requires": tuple(item["requires"])})) for item in payload["wheels"])
            resources_class, handle_class = ((ResearchResourceBudget, ObjectDatasetHandle)
                                             if expected_profile == RESOURCE_PROFILE else (ExecutionBudget, DatasetHandle))
            datasets = tuple(handle_class(**{
                key: UUID(value) if key in ("workspace_id", "project_id", "dataset_id", "version_id") else value
                for key, value in item.items()
            }) for item in payload["datasets"])
            verified = cls(
                workspace_id, project_id, payload["image_ref"], resources_class(**payload["resources"]),
                tuple(payload["wheel_roots"]), wheels, datasets,
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Environment provenance is invalid") from error
        if verified.provenance() != payload:
            raise ValueError("Environment provenance does not match the approved pin")
        return verified