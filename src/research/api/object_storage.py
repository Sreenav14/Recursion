"""Versioned storage for source, artifact and campaign report bytes."""

import hashlib
from dataclasses import dataclass
from typing import Protocol

API_BUCKETS = ("ar-sources", "ar-artifacts", "ar-reports")


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class ObjectStorageError(RuntimeError):
    """An object could not be stored or verified."""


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

    def check_ready(self) -> None:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            for bucket in API_BUCKETS:
                if self._s3.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
                    raise ObjectStorageError("An API object bucket has versioning disabled.")
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("MinIO bucket readiness check failed.") from error

    def put(self, bucket: str, key: str, content: bytes) -> str:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            reused = False
            try:
                response = self._s3.put_object(
                    Bucket=bucket, Key=key, Body=content,
                    IfNoneMatch="*", ServerSideEncryption="AES256",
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
        if reused or response.get("ServerSideEncryption") != "AES256":
            self.read(ObjectRef(bucket, key, version, sha256_hex(content), len(content)))
        return version

    def read(self, ref: ObjectRef) -> bytes:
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
                content = stream.read(ref.size_bytes + 1)
        except (BotoCoreError, ClientError, OSError) as error:
            raise ObjectStorageError("MinIO could not read the object.") from error
        if len(content) != ref.size_bytes or sha256_hex(content) != ref.sha256:
            raise ObjectStorageError("The MinIO object did not match its recorded checksum and size.")
        return content
