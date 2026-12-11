"""Scoped access to approved immutable runtime catalog rows."""
from ..experiments.runtime_catalog import RuntimeManifest, RuntimeRequest, manifest_bytes, resolve_runtime
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment


class RuntimeCatalog:
    @staticmethod
    def register(cursor, scope, manifest: RuntimeManifest):
        if type(manifest) is not RuntimeManifest:
            raise TypeError("A validated runtime manifest is required")
        cursor.execute("SELECT ar.register_runtime_revision(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, manifest.digest, manifest_bytes(manifest)))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def decide(cursor, scope, runtime_sha256, *, approve: bool):
        if type(approve) is not bool:
            raise TypeError("Exact approval or revocation is required")
        cursor.execute("SELECT ar.decide_runtime_revision(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, runtime_sha256, approve))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def approved(cursor, scope, image_ref=None):
        cursor.execute("SELECT to_regprocedure('ar.resolve_runtime_catalog(uuid,uuid,text)') IS NOT NULL")
        if not (row := cursor.fetchone()) or not row[0]:
            return {}
        cursor.execute("SELECT * FROM ar.resolve_runtime_catalog(%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, image_ref))
        rows = cursor.fetchall()
        if len(rows) > 64:
            raise PermissionError("Runtime catalog lookup exceeds its bounded result")
        result = {}
        for claimed_digest, raw in rows:
            import json
            manifest = RuntimeManifest.model_validate_json(json.dumps(raw))
            if claimed_digest != manifest.digest or (image_ref is not None and manifest.image_ref != image_ref):
                raise PermissionError("Runtime catalog provenance mismatch")
            result[claimed_digest] = manifest
        return result

    @classmethod
    def select(cls, cursor, scope, request):
        return resolve_runtime(request, cls.approved(cursor, scope))

    @staticmethod
    def _python_eligible(manifest):
        return (manifest.language == "python" and manifest.adapter == "research-python-v2"
                and manifest.platform == "linux/amd64" and "run" in manifest.capabilities)

    @classmethod
    def select_python(cls, cursor, scope, request):
        if (type(request) is not RuntimeRequest or request.language != "python"
                or request.platform != "linux/amd64" or "run" not in request.capabilities):
            raise PermissionError("An exact Python runtime request with run capability is required")
        entries = cls.approved(cursor, scope)
        eligible = {digest: manifest for digest, manifest in entries.items() if cls._python_eligible(manifest)}
        return resolve_runtime(request, eligible)

    @classmethod
    def python_images(cls, cursor, scope):
        """Bound readiness fanout without silently preferring one approved pin."""
        entries = [manifest for manifest in cls.approved(cursor, scope).values() if cls._python_eligible(manifest)]
        if len(entries) > 8 or len({manifest.image_digest for manifest in entries}) != len(entries):
            raise PermissionError("Scoped Python runtime readiness is ambiguous or exceeds its bound")
        return tuple(sorted(manifest.image_ref for manifest in entries))

    @classmethod
    def resolve_image(cls, cursor, scope, image_ref):
        matches = [manifest for manifest in cls.approved(cursor, scope, image_ref).values()
                   if cls._python_eligible(manifest)]
        return matches[0] if len(matches) == 1 else None

    @classmethod
    def approved_image(cls, cursor, scope, image_ref):
        return cls.resolve_image(cursor, scope, image_ref) is not None

    @classmethod
    def select_image(cls, cursor, scope):
        matches = cls.python_images(cursor, scope)
        return matches[0] if len(matches) == 1 else None

    @classmethod
    def match_environment(cls, cursor, scope, environment: ResearchEnvironment, *, request=None):
        if (type(environment) is not ResearchEnvironment or environment.profile != RESOURCE_PROFILE
                or (environment.workspace_id, environment.project_id) != (scope.workspace_id, scope.project_id)):
            return False
        if request is None:
            approved = cls.resolve_image(cursor, scope, environment.image_ref)
        else:
            match = cls.select_python(cursor, scope, request)
            approved = match[1] if match is not None else None
            # Readiness/claims for an OCI image are also exact. Do not bind a
            # request whose ref is ambiguous or was revoked during resolution.
            if approved is not None and cls.resolve_image(cursor, scope, environment.image_ref) != approved:
                return False
        if not approved or approved.image_ref != environment.image_ref:
            return False
        wheels = {(w.name, w.version, w.filename, w.sha256, frozenset(w.requires)) for w in environment.wheels}
        catalog = {(w.name, w.version, w.filename, w.sha256, frozenset(w.requires)) for w in approved.dependencies}
        return wheels == catalog and frozenset(environment.wheel_roots) == frozenset(approved.dependency_roots)

