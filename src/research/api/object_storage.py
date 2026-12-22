"""Versioned storage for source, artifact and campaign report bytes."""

import hashlib
import re
from dataclasses import dataclass
from typing import Protocol

API_BUCKETS = ("ar-sources", "ar-artifacts", "ar-reports")


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def baseline_source_metadata_eligible(workspace_id, project_id, ref, media_type):
    """One bounded versioned manual workspace candidate; not executable approval."""
    version = ref.version_id
    prefix = f"{workspace_id}/{project_id}/manual/"
    staged = f"{workspace_id}/{project_id}/reference-workspaces/"
    manual_path = (isinstance(ref.key, str) and ref.key.startswith(prefix)
                   and re.fullmatch(r"[0-9a-f]{64}", ref.key[len(prefix):]) is not None)
    staged_path = (isinstance(ref.sha256, str) and re.fullmatch(r"[0-9a-f]{64}", ref.sha256) is not None
                   and ref.key == staged + ref.sha256)
    return (ref.bucket == "ar-artifacts" and media_type == "application/json"
            and type(ref.size_bytes) is int and 2 <= ref.size_bytes <= 48_000
            and (manual_path or staged_path)
            and type(version) is str and 1 <= len(version) <= 256 and version.isprintable()
            and version == version.strip() and version.casefold() != "null")


class ObjectStorageError(RuntimeError):
    """An object could not be stored or verified."""


class ObjectReadDenied(ObjectStorageError):
    """The local storage policy rejected a read before dispatch."""


@dataclass(frozen=True)
class ObjectRef:
    bucket: str
    key: str
    version_id: str
    sha256: str
    size_bytes: int


class ObjectStorage(Protocol):
    def check_ready(self) -> None: ...
    def put(self, bucket: str, key: str, content: bytes) -> str: ...
    def read(self, ref: ObjectRef) -> bytes: ...


class MemoryObjectStorage:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def check_ready(self) -> None:
        pass

    def put(self, bucket: str, key: str, content: bytes) -> str:
        self.objects.setdefault((bucket, key), content)
        return "memory"

    def read(self, ref: ObjectRef) -> bytes:
        return self.objects[ref.bucket, ref.key]


class MinioObjectStorage:
    def __init__(self, s3) -> None:
        self._s3 = s3

    def service_ready(self) -> bool:
        """Check the configured MinIO service without listing or reading bucket contents."""
        from urllib.error import URLError
        from urllib.parse import urlsplit
        from urllib.request import HTTPRedirectHandler, build_opener

        class NoRedirects(HTTPRedirectHandler):
            def redirect_request(self, request, file, code, message, headers, new_url):
                return None

        endpoint = getattr(getattr(self._s3, "meta", None), "endpoint_url", "")
        origin = urlsplit(endpoint)
        if (not origin.hostname or origin.username is not None or origin.password is not None
                or origin.path not in ("", "/") or origin.query or origin.fragment
                or origin.scheme not in ("http", "https")):
            return False
        try:
            with build_opener(NoRedirects()).open(endpoint.rstrip("/") + "/minio/health/ready", timeout=2) as response:
                return response.status == 200
        except (URLError, OSError, ValueError):
            return False

    def check_ready(self) -> None:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            for bucket in API_BUCKETS:
                if self._s3.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
                    raise ObjectStorageError("An API object bucket has versioning disabled.")
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("MinIO bucket readiness check failed.") from error

    def put(self, bucket: str, key: str, content: bytes) -> str:
        version, verify = self._put(bucket, key, content)
        if verify:
            self.read(ObjectRef(bucket, key, version, sha256_hex(content), len(content)))
        return version

    def put_stream(self, bucket: str, key: str, stream, *, size_bytes: int, sha256: str) -> str:
        stream.seek(0)
        version, _ = self._put(bucket, key, stream, ContentLength=size_bytes)
        self._read(ObjectRef(bucket, key, version, sha256, size_bytes), collect=False)
        return version

    def _put(self, bucket: str, key: str, content, **options):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            reused = False
            try:
                response = self._s3.put_object(
                    Bucket=bucket, Key=key, Body=content,
                    IfNoneMatch="*", ServerSideEncryption="AES256", **options,
                )
            except ClientError as error:
                if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                    raise
                response = self._s3.head_object(Bucket=bucket, Key=key)
                reused = True
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("MinIO could not store the object.") from error
        version = response.get("VersionId")
        if not version or version == "null":
            raise ObjectStorageError("MinIO did not confirm a versioned write.")
        return version, reused or response.get("ServerSideEncryption") != "AES256"

    def read(self, ref: ObjectRef) -> bytes:
        return self._read(ref, collect=True)

    def verify(self, ref: ObjectRef) -> None:
        self._read(ref, collect=False)

    def copy_verified(self, ref: ObjectRef, sink, *, max_bytes: int) -> None:
        """Copy an exact version to a disposable sink, never to a published file.

        Callers must discard the sink if this raises. No unversioned retry.
        """
        if (type(max_bytes) is not int or type(ref.size_bytes) is not int
                or not 1 <= ref.size_bytes <= max_bytes):
            raise ObjectStorageError("The MinIO object exceeds the approved transfer limit.")
        self._read(ref, collect=False, sink=sink)

    def _read(self, ref: ObjectRef, *, collect: bool, sink=None) -> bytes:
        from botocore.exceptions import BotoCoreError, ClientError

        if not ref.version_id or ref.version_id == "null":
            raise ObjectStorageError("The object is missing its exact MinIO version.")
        try:
            response = self._s3.get_object(
                Bucket=ref.bucket, Key=ref.key, VersionId=ref.version_id)
            with response["Body"] as stream:
                if (response.get("VersionId") != ref.version_id
                        or response.get("ServerSideEncryption") != "AES256"):
                    raise ObjectStorageError("MinIO returned an unexpected object version.")
                content = bytearray()
                checksum = hashlib.sha256()
                count = 0
                while count <= ref.size_bytes:
                    chunk = stream.read(min(64 * 1024, ref.size_bytes - count + 1))
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > ref.size_bytes:
                        break
                    checksum.update(chunk)
                    if collect:
                        content.extend(chunk)
                    if sink is not None and sink.write(chunk) != len(chunk):
                        raise ObjectStorageError("The verified transfer sink did not accept all bytes.")
        except (BotoCoreError, ClientError, OSError) as error:
            raise ObjectStorageError("MinIO could not read the object.") from error
        if count != ref.size_bytes or checksum.hexdigest() != ref.sha256:
            raise ObjectStorageError("The MinIO object did not match its recorded checksum and size.")
        return bytes(content)
