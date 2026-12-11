"""Runtime-independent boundary for provisionally approved trusted fixtures."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Protocol
from uuid import UUID


FIXTURE = "sandbox-smoke-v1"
MAX_CAPTURE_BYTES = 4096
MAX_RETAINED_ARTIFACT_BYTES = 1024 * 1024


def fixture_artifact_key(attempt_id: UUID, digest: str) -> str:
    return f"sandbox-fixtures/{attempt_id}/{digest}"


@dataclass(frozen=True)
class RetainedArtifact:
    version_id: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class Output:
    text: str
    size_bytes: int
    sha256: str

    @classmethod
    def capture(cls, data: bytes):
        if len(data) > MAX_CAPTURE_BYTES:
            raise ValueError("Fixture output exceeded its approved size")
        return cls(data.decode("utf-8"), len(data), sha256(data).hexdigest())


@dataclass(frozen=True)
class ExecutionReceipt:
    runtime_version: str
    image_digest: str
    exit_code: int
    stdout: Output
    stderr: Output
    artifact: Output
    cpu_time_ns: int | None
    memory_bytes: int | None
    upper_used_bytes: int | None
    retained_artifact: RetainedArtifact | None = None

    def serialize(self):
        return asdict(self)


class SandboxProvider(Protocol):
    async def run_fixture(self, attempt_id: UUID) -> ExecutionReceipt: ...

    async def destroy(self, attempt_id: UUID) -> None: ...
