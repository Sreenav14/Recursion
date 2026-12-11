"""Private streaming primitives for the opt-in object-backed execution profile.

No SDK paths or MinIO credentials come from candidate code. A runner must keep
egress sealed from the candidate before using the collection primitives.
"""

from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
import re
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID

from ..api.object_storage import ObjectRef
from .research_environment import ObjectDatasetHandle, RESOURCE_PROFILE, ResearchEnvironment

_CHUNK = 64 * 1024
_OUTPUT_POLICY = {"predictions": ("ar-artifacts", "predictions"),
                  "model": ("ar-artifacts", "models")}


@dataclass(frozen=True, slots=True)
class FileReceipt:
    sha256: str
    size_bytes: int

    def __post_init__(self):
        if (not isinstance(self.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
                or type(self.size_bytes) is not int or self.size_bytes < 1):
            raise ValueError("Invalid bounded file receipt")


def dataset_object_key(handle: ObjectDatasetHandle) -> str:
    if type(handle) is not ObjectDatasetHandle:
        raise TypeError("Expected an approved object dataset handle")
    return (f"research-features/{handle.workspace_id}/{handle.project_id}/"
            f"{handle.dataset_id}/{handle.version_id}/{handle.content_sha256}")


def verify_dataset_object(environment: ResearchEnvironment, handle: ObjectDatasetHandle, ref: ObjectRef):
    """Require the exact scoped versioned public object before any MinIO I/O."""
    if (not isinstance(environment, ResearchEnvironment) or environment.profile != RESOURCE_PROFILE
            or handle not in environment.datasets or type(ref) is not ObjectRef
            or (ref.bucket, ref.key) != ("ar-sources", dataset_object_key(handle))
            or ref.version_id in ("", "null") or not isinstance(ref.version_id, str)
            or (ref.sha256, ref.size_bytes) != (handle.content_sha256, handle.byte_count)):
        raise PermissionError("The object does not match this approved feature dataset")


async def stage_verified_file(sink, source: BinaryIO, *, expected: FileReceipt, max_bytes: int):
    """Stream a preverified private spool to a fixed fresh guest path before launch."""
    if (type(max_bytes) is not int or type(expected.size_bytes) is not int
            or not 1 <= expected.size_bytes <= max_bytes):
        raise ValueError("Dataset staging exceeds the channel limit")
    size = 0
    digest = sha256()
    source.seek(0)
    async with sink:
        while block := source.read(min(_CHUNK, expected.size_bytes + 1 - size)):
            size += len(block)
            if size > expected.size_bytes:
                raise ValueError("Dataset staging exceeds the approved size")
            digest.update(block)
            await sink.write(block)
    if size != expected.size_bytes or digest.hexdigest() != expected.sha256:
        raise ValueError("Dataset staging did not match the approved digest and length")
    return expected


async def collect_sealed_stream(stream, spool: BinaryIO, *, max_bytes: int):
    """Copy a bounded binary stream from a trusted egress file to a disposable spool."""
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("This output channel is not approved")
    size = 0
    digest = sha256()
    async for block in stream:
        if type(block) is not bytes or not block:
            raise ValueError("Invalid binary output block")
        size += len(block)
        if size > max_bytes:
            raise ValueError("Output exceeded the independently approved channel limit")
        if spool.write(block) != len(block):
            raise OSError("The private spool did not accept the complete block")
        digest.update(block)
    if not size:
        raise ValueError("Output channel produced no data")
    spool.seek(0)
    return FileReceipt(digest.hexdigest(), size)


def retain_sealed_file(store, spool: BinaryIO, *, scope, attempt: UUID, channel: str, receipt: FileReceipt):
    """Publish exact version and checksum only; callers own fenced receipt/retention."""
    identifiers = (scope.workspace_id, scope.project_id, attempt)
    if (any(type(value) is not UUID or value.int == 0 for value in identifiers)
            or channel not in _OUTPUT_POLICY or not isinstance(receipt, FileReceipt)):
        raise ValueError("Expected a known channel and exact scoped attempt identity")
    spool.seek(0, 2)
    if spool.tell() != receipt.size_bytes:
        raise ValueError("Sealed output size changed before retention")
    spool.seek(0)
    if file_digest(spool, "sha256").hexdigest() != receipt.sha256:
        raise ValueError("Sealed output digest changed before retention")
    spool.seek(0)
    bucket, name = _OUTPUT_POLICY[channel]
    key = f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt}/{name}/{receipt.sha256}"
    version = store.put_stream(bucket, key, spool, size_bytes=receipt.size_bytes, sha256=receipt.sha256)
    if not isinstance(version, str) or version in ("", "null"):
        raise ValueError("Storage service did not confirm an immutable version")
    return ObjectRef(bucket, key, version, receipt.sha256, receipt.size_bytes)


def copy_feature_object(store, environment: ResearchEnvironment, handle: ObjectDatasetHandle, ref: ObjectRef):
    """Resolve into an anonymous spool; caller must close it before releasing the lease."""
    verify_dataset_object(environment, handle, ref)
    spool = TemporaryFile()
    try:
        store.copy_verified(ref, spool, max_bytes=environment.resources.max_dataset_bytes)
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def check_evaluation_capacity(environment: ResearchEnvironment, *, cases):
    """Bound evaluator-only data independently of dataset, outputs and console logs.

    The evaluator must still validate the scoped cohort fingerprint and metric schema.
    Only call this on a sequence decoded from a bounded, already verified object.
    """
    if not isinstance(environment, ResearchEnvironment) or environment.profile != RESOURCE_PROFILE:
        raise PermissionError("Expected the independently approved object resource profile")
    budget = environment.resources
    if not isinstance(cases, (list, tuple)) or not 1 <= len(cases) <= budget.max_evaluation_samples:
        raise ValueError("Evaluation set exceeds the approved sample count")
    size = 2
    encoder = json.JSONEncoder(allow_nan=False, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError("Invalid evaluation case")
        if "candidate_ids" in case:
            universe = case["candidate_ids"]
            if (not isinstance(universe, (tuple, list))
                    or not 1 <= len(universe) <= budget.max_candidates_per_sample):
                raise ValueError("Evaluation candidate universe exceeds the approved bound")
        size += bool(index)
        for fragment in encoder.iterencode(case):
            size += len(fragment.encode("ascii"))
            if size > budget.max_evaluation_bytes:
                raise ValueError("Evaluation data exceeds the independently approved byte limit")
    return size

