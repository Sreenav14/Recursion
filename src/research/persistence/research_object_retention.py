"""Fenced expiration of exact, project-scoped research object versions.

The retention metadata adapter owns eligibility and concurrency: it may claim
only expired objects with no active evaluator or publication reference. A
successful settlement updates retention state, not the immutable receipt.
Nothing here grants credentials or connects to a database.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import re
from typing import Protocol
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..kernel import Scope


class RetentionStatus(StrEnum):
    REMOVED = "removed"
    ALREADY_ABSENT = "already_absent"
    ACCESS_DENIED = "access_denied"
    UNAVAILABLE = "unavailable"
    UNCONFIRMED = "unconfirmed"
    INVALID_CLAIM = "invalid_claim"
    LOST_CLAIM = "lost_claim"


@dataclass(frozen=True, slots=True)
class RetentionClaim:
    scope: Scope
    attempt_id: UUID
    lease_token: UUID
    channel: str
    ref: ObjectRef
    retention_until: datetime


class RetentionMetadata(Protocol):
    # Claim selection must be atomic, confirm expiration at DB time, and exclude
    # versions needed by an active evaluator or a live publication reference.
    def claim_expired(self, scope: Scope) -> RetentionClaim | None: ...
    def still_active(self, claim: RetentionClaim) -> bool: ...
    # Fence settlement against the exact claim; retain ref and audit outcome.
    # Retry failures under existing backoff, never mark physical absence on error.
    def finish(self, claim: RetentionClaim, result: RetentionStatus) -> bool: ...


def _uuid(value) -> bool:
    return type(value) is UUID and value.int != 0


def _validate_receipt(scope: Scope, claim: RetentionClaim) -> bool:
    if not isinstance(scope, Scope) or not isinstance(claim, RetentionClaim) or claim.scope != scope:
        return False
    if (not all(_uuid(value) for value in (scope.workspace_id, scope.project_id, claim.attempt_id, claim.lease_token))
            or claim.channel not in ("models", "predictions") or type(claim.ref) is not ObjectRef):
        return False
    ref = claim.ref
    if (type(ref.sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", ref.sha256) is None
            or type(ref.size_bytes) is not int or ref.size_bytes < 1
            or type(ref.version_id) is not str or ref.version_id.casefold() == "null"
            or not re.fullmatch(r"[!-~]{1,1024}", ref.version_id)):
        return False
    expected_key = (f"research-results/{scope.workspace_id}/{scope.project_id}/"
                    f"{claim.attempt_id}/{claim.channel}/{ref.sha256}")
    return (ref.bucket, ref.key) == ("ar-artifacts", expected_key)


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


class MinioResearchVersionDeletion:
    """Use a cleanup-only project credential scoped to DeleteObjectVersion."""

    def __init__(self, s3, *, scope: Scope):
        self._s3 = s3
        self._scope = scope

    def __call__(self, claim: RetentionClaim) -> RetentionStatus:
        from botocore.exceptions import BotoCoreError, ClientError

        if not _validate_receipt(self._scope, claim):
            return RetentionStatus.INVALID_CLAIM
        ref = claim.ref
        try:
            response = self._s3.delete_object(Bucket=ref.bucket, Key=ref.key, VersionId=ref.version_id)
        except ClientError as error:
            details = error.response
            code = details.get("Error", {}).get("Code")
            status = details.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in (401, 403) or code in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
                return RetentionStatus.ACCESS_DENIED
            if status == 404 and code == "NoSuchVersion":
                return RetentionStatus.ALREADY_ABSENT
            if status == 429 or (type(status) is int and status >= 500):
                return RetentionStatus.UNAVAILABLE
            return RetentionStatus.UNCONFIRMED
        except (BotoCoreError, OSError):
            return RetentionStatus.UNAVAILABLE
        if (not isinstance(response, dict)
                or not isinstance(response.get("ResponseMetadata"), dict)
                or response["ResponseMetadata"].get("HTTPStatusCode") != 204
                or ("VersionId" in response and response["VersionId"] != ref.version_id)
                or response.get("DeleteMarker") is True):
            return RetentionStatus.UNCONFIRMED
        # An exact-version DELETE may acknowledge an already missing version.
        return RetentionStatus.REMOVED


def sweep_one_research_object(
    metadata: RetentionMetadata, *, scope: Scope, delete_version: MinioResearchVersionDeletion,
    now=None,
) -> RetentionStatus | None:
    """Consume one claim; a conflicting settlement never erases its metadata."""
    current = now
    if current is not None and not _aware(current):
        raise ValueError("Retention requires a timezone-aware clock")
    claim = metadata.claim_expired(scope)
    if claim is None:
        return None
    if not _validate_receipt(scope, claim):
        # Unexpected wrong identity cannot be trusted even to settle metadata.
        return RetentionStatus.INVALID_CLAIM
    current = datetime.now(timezone.utc) if current is None else current
    if not _aware(claim.retention_until) or claim.retention_until > current:
        return RetentionStatus.INVALID_CLAIM
    if metadata.still_active(claim) is not True:
        return RetentionStatus.LOST_CLAIM
    outcome = delete_version(claim)
    if type(outcome) is not RetentionStatus:
        outcome = RetentionStatus.UNCONFIRMED
    if metadata.finish(claim, outcome) is not True:
        return RetentionStatus.LOST_CLAIM
    return outcome


class ObjectRetentionMetadata:
    """Use scoped existing execution/control logins; no direct table grants."""

    def __init__(self, connect, scope: Scope, *, cleanup_lease_seconds=45):
        if (type(cleanup_lease_seconds) is not int or not 5 <= cleanup_lease_seconds <= 300
                or not isinstance(scope, Scope) or not _uuid(scope.workspace_id) or not _uuid(scope.project_id)):
            raise ValueError("A bounded object retention scope and lease are required")
        self._connect = connect
        self._scope = scope
        self._lease_seconds = cleanup_lease_seconds

    def _call(self, operation, args, *, runner=False):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_execution" if runner else "SET LOCAL ROLE ar_control")
            cursor.execute("SELECT set_config('app.workspace_id',%s,true)", (str(self._scope.workspace_id),))
            cursor.execute(operation, (self._scope.workspace_id, self._scope.project_id, *args))
            return cursor.fetchone()[0]

    @staticmethod
    def _intent(job_id, owner, fence, attempt, channel):
        return (_uuid(job_id) and _uuid(attempt) and type(owner) is str and 1 <= len(owner.strip()) <= 128
                and type(fence) is int and 1 <= fence < 2**63 and channel in ("models", "predictions"))

    def reserve_put(self, job_id, owner, fence, *, attempt, channel, receipt) -> bool:
        """Claim a single bounded slot before uploading into the immutable prefix."""
        if (not self._intent(job_id, owner, fence, attempt, channel)
                or not isinstance(getattr(receipt, "sha256", None), str)
                or not re.fullmatch(r"[0-9a-f]{64}", receipt.sha256)
                or type(getattr(receipt, "size_bytes", None)) is not int
                or not 1 <= receipt.size_bytes <= 4194304):
            return False
        return self._call("SELECT ar.reserve_research_object_put(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                          (job_id, owner, fence, attempt, channel, receipt.sha256, receipt.size_bytes), runner=True) is True

    def record_put(self, job_id, owner, fence, *, attempt, channel, ref) -> bool:
        """Remember the plain exact version even if the paired result cannot settle."""
        if not self._intent(job_id, owner, fence, attempt, channel):
            return False
        synthetic = RetentionClaim(self._scope, attempt, attempt, channel, ref, datetime.now(timezone.utc))
        if not _validate_receipt(self._scope, synthetic):
            return False
        from dataclasses import asdict
        from psycopg.types.json import Jsonb

        return self._call("SELECT ar.record_research_object_put(%s,%s,%s,%s,%s,%s,%s,%s::jsonb)",
                          (job_id, owner, fence, attempt, channel, Jsonb(asdict(ref))), runner=True) is True

    def claim_expired(self, scope: Scope) -> RetentionClaim | None:
        if self._scope != scope:
            return None
        row = self._call("SELECT ar.claim_research_object_removal(%s,%s,%s)", (self._lease_seconds,))
        if row is None:
            return None
        try:
            return RetentionClaim(scope, UUID(row["attempt_id"]), UUID(row["lease_token"]), row["channel"],
                                  ObjectRef(**row["ref"]), datetime.fromisoformat(row["retention_until"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("Invalid scoped object retention metadata") from None

    def still_active(self, claim: RetentionClaim) -> bool:
        if not _validate_receipt(self._scope, claim):
            return False
        return self._call("SELECT ar.active_research_object_removal(%s,%s,%s,%s,%s,%s)",
                          (claim.attempt_id, claim.channel, claim.lease_token, claim.ref.version_id)) is True

    def finish(self, claim: RetentionClaim, result: RetentionStatus) -> bool:
        if (not _validate_receipt(self._scope, claim) or type(result) is not RetentionStatus
                or result in (RetentionStatus.INVALID_CLAIM, RetentionStatus.LOST_CLAIM)):
            return False
        return self._call("SELECT ar.finish_research_object_removal(%s,%s,%s,%s,%s,%s,%s)",
                          (claim.attempt_id, claim.channel, claim.lease_token, claim.ref.version_id, result.value)) is True

    def status(self):
        """Return bounded aggregate usage and blocked cleanup counts, never object refs."""
        return self._call("SELECT ar.research_object_retention_status(%s,%s)", ())

