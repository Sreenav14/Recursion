"""Resolve the split credentials for an explicitly authorized reference staging scope."""
import json
from hashlib import sha256

from ..api.object_storage import ObjectStorageError

from ..kernel import Scope
from .python_commissioning import import_scope_key
from .python_storage_live import hot_python_role_environment

REFERENCE_STAGING_ROLES = frozenset(("reference-stage-writer", "reference-stage-reader"))


def configured_reference_scope(env):
    raw = env.get("RECURSION_REFERENCE_STAGING_PROJECT_SCOPE")
    if not raw:
        return None
    try:
        scope = Scope.parse(*raw.split("/"))
        if raw != f"{scope.workspace_id}/{scope.project_id}" or not scope.workspace_id.int or not scope.project_id.int:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise PermissionError("Reference staging requires one canonical project scope.") from error
    return scope


class _ReferenceStagingWriter:
    def __init__(self, client):
        self._client = client

    def put(self, bucket, key, content):
        from botocore.exceptions import BotoCoreError, ClientError

        if type(content) is not bytes or not content or key.rsplit("/", 1)[-1] != sha256(content).hexdigest():
            raise ObjectStorageError("Reference staging requires a content-addressed manifest.")
        try:
            response = self._client.put_object(
                Bucket=bucket, Key=key, Body=content, ContentLength=len(content),
                IfNoneMatch="*", ServerSideEncryption="AES256",
            )
        except (BotoCoreError, ClientError) as error:
            # Never HEAD/read or overwrite a pre-existing object. An orphan
            # after a catalog failure is left for explicit reconciliation.
            raise ObjectStorageError("Reference staging could not confirm a new version.") from error
        version = response.get("VersionId")
        if not isinstance(version, str) or not 0 < len(version) <= 1024 or not version.isprintable() or version.lower() == "null":
            raise ObjectStorageError("Reference staging did not receive a valid object version.")
        return version


def build_reference_staging_writer(env, client_factory):
    from .scoped_lab_python import _scoped_client

    scope = configured_reference_scope(env)
    if scope is None:
        return None
    try:
        hot = hot_python_role_environment(env, "api")
        source = env if hot is None else hot
        pair = json.loads(source["RECURSION_REFERENCE_STAGING_KEYS"])[import_scope_key(scope)]
        if type(pair) is not list or len(pair) != 2 or not all(isinstance(item, str) and item for item in pair):
            return None
        return _ReferenceStagingWriter(_scoped_client("reference-stage-writer", scope, pair, client_factory))
    except (KeyError, TypeError, ValueError, PermissionError):
        return None



def build_reference_download_reader(env, scope, client_factory):
    """Use only the read-only role delivered for the exact staged scope."""
    from .scoped_lab_python import _scoped_store

    if type(scope) is not Scope or scope != configured_reference_scope(env):
        return None
    try:
        hot = hot_python_role_environment(env, "api")
        source = env if hot is None else hot
        pairs = json.loads(source["RECURSION_REFERENCE_DOWNLOAD_KEYS"])
        key = import_scope_key(scope)
        if type(pairs) is not dict or set(pairs) != {key}:
            return None
        pair = pairs[key]
        if type(pair) is not list or len(pair) != 2 or not all(isinstance(item, str) and item for item in pair):
            return None
        return _scoped_store("reference-stage-reader", scope, pair, client_factory)
    except (KeyError, TypeError, ValueError, PermissionError):
        return None
