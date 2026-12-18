"""Read only versioned feature inputs for the supervisor's selected projects."""
import json

from ..api.object_storage import ObjectStorageError
from ..kernel import Scope
from .python_commissioning import explicit_python_scopes, import_scope_key
from .python_storage_live import hot_python_role_environment


class ReferenceFeatureStore:
    def __init__(self, env, client_factory):
        self.env = env
        self.scopes = explicit_python_scopes(env)
        self.client_factory = client_factory

    def read(self, ref):
        from .scoped_lab_python import _scoped_store

        try:
            prefix, workspace, project, *_ = ref.key.split("/")
            scope = Scope.parse(workspace, project)
            if prefix != "research-features" or scope not in self.scopes:
                raise PermissionError
            generation = hot_python_role_environment(self.env, "api")
            source = self.env if generation is None else generation
            credentials = json.loads(source["RECURSION_PYTHON_REVIEW_FEATURE_KEYS"])[import_scope_key(scope)]
            if (type(credentials) is not list or len(credentials) != 2
                    or not all(isinstance(v, str) and v for v in credentials)):
                raise PermissionError
            return _scoped_store("feature-reader", scope, credentials, self.client_factory).read(ref)
        except (PermissionError, ValueError, TypeError, KeyError) as exc:
            raise ObjectStorageError("A scoped feature reader is not available for this project.") from exc
