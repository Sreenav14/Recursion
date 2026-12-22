"""Owner-scoped Python storage commissioning for the existing dev launcher.

The existing one-shot Compose storage-init service is the only process using
MinIO administrator credentials. No API, worker, or agent receives them.
"""
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from uuid import UUID

from ..kernel import Scope
from .pilot_replay_store import OwnerPilotReplayStore, _dpapi
from .primary_profile import REGULAR_WORKSPACE
from itertools import chain
from .python_commissioning import (
    active_exact_python_scopes, additional_import_scopes, discover_regular_python_projects, explicit_python_scopes,
    import_scope_key,
)
from .reference_staging import configured_reference_scope, REFERENCE_STAGING_ROLES
from .python_project_enrollment import MAX_PROJECTS_PER_PASS, python_project_grants


_NAME = "regular-python-projects.dpapi"
_LIMIT = 48 * 1024
_ROLES = frozenset(("runner", "prediction", "cases"))
_MANIFEST_ROLES = frozenset(("manifest-reader", "manifest-writer"))
_IMPORT_ROLES = frozenset(("feature-import", "case-import"))
_REVIEW_ROLES = frozenset(("review-feature", "cases"))

# Fixed operator script. Policy text and newly minted project credentials come
# over stdin; use the same existing in-network administration channel. Never
# let Compose/MC exception text or credential-bearing arguments reach logs.
_BOOTSTRAP_SCRIPT = """
import json, os, subprocess, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

items = json.load(sys.stdin)
if type(items) is not list or not 1 <= len(items) <= 20:
    raise SystemExit(1)
pair = (os.environ["RECURSION_S3_ACCESS_KEY"], os.environ["RECURSION_S3_SECRET_KEY"])
environment = dict(os.environ, MC_HOST_local="http://{}:{}@object-store:9000".format(
    *(quote(value, safe="") for value in pair)))
with TemporaryDirectory() as temp:
    def mc(*args):
        cmd = ["mc", "--config-dir", temp, "admin", *args]
        return subprocess.run(cmd, env=environment, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5, check=False).returncode
    created = []
    phase = "input"
    try:
        for item in items:
            name = item["access_key"]
            policy = Path(temp) / (name + ".json")
            policy.write_text(json.dumps(item["policy"]), encoding="utf-8")
            phase = "identity"
            if mc("user", "info", "local", name) == 0:
                raise RuntimeError("identity already exists")
            if mc("user", "add", "local", name, item["secret_key"]) != 0:
                raise RuntimeError("identity creation failed")
            created.append(name)
            phase = "policy"
            if (mc("policy", "create", "local", name, str(policy)) != 0 or
                    mc("policy", "attach", "local", name, "--user", name) != 0):
                raise RuntimeError("policy reconciliation failed")
    except Exception:
        print("recursion-storage-bootstrap:" + phase, file=sys.stderr, flush=True)
        for name in reversed(created):
            try:
                mc("user", "remove", "local", name)
                mc("policy", "remove", "local", name)
            except Exception:
                pass
        raise SystemExit(1) from None
"""


@dataclass(frozen=True, slots=True)
class PythonStorageStartup:
    """Ephemeral service environment slices, never a shared base environment."""
    projects: tuple[str, ...]
    _credentials: dict = field(repr=False)
    _import_credentials: dict = field(default_factory=dict, repr=False)
    hot_public: dict = field(default_factory=dict, repr=False)
    _hot_workers: dict = field(default_factory=dict, repr=False)
    _baseline_credentials: dict = field(default_factory=dict, repr=False)
    _review_case_credentials: dict = field(default_factory=dict, repr=False)
    _review_feature_credentials: dict = field(default_factory=dict, repr=False)
    commissioned_scopes: tuple[str, ...] = ()
    _reference_staging_credentials: dict = field(default_factory=dict, repr=False)
    _deliver_reference_download_reader: bool = False

    def owner_baseline_writer(self, scope):
        """Only the existing owner supervisor receives this setup-only credential."""
        if type(scope) is not Scope:
            raise PermissionError("Baseline setup must stay in the selected project scope")
        pair = self._baseline_credentials.get(import_scope_key(scope))
        return tuple(pair) if pair else None

    def review_cases(self, scope):
        """Only the existing owner supervisor receives this review-only credential."""
        pair = self._review_case_credentials.get(import_scope_key(scope))
        return tuple(pair) if pair else None

    def review_features(self, scope):
        pair = self._review_feature_credentials.get(import_scope_key(scope))
        return tuple(pair) if pair else None

    def public_launch_environment(self):
        return self.public_environment() | self.hot_public

    def worker_launch_environment(self, lane):
        if not self._hot_workers:
            return self.worker_environment(lane)
        if lane not in self._hot_workers:
            raise PermissionError("Unknown Python storage worker lane")
        return self._hot_workers[lane]

    def public_environment(self):
        if not self.projects and not self.commissioned_scopes:
            return {}
        result = {
            "RECURSION_ENABLE_PHASE1_PYTHON": "1",
        }
        if self.projects:
            result.update(RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON="1",
                          RECURSION_REGULAR_PYTHON_PROJECTS=json.dumps(self.projects))
        if self.commissioned_scopes:
            result["RECURSION_PYTHON_COMMISSIONED_PROJECT_SCOPES"] = json.dumps(self.commissioned_scopes)
        return result

    def worker_environment(self, lane):
        if lane == "api":
            result = ({"RECURSION_PYTHON_REVIEW_FEATURE_KEYS": json.dumps(self._review_feature_credentials)}
                      if self._review_feature_credentials else {})
            if self._reference_staging_credentials:
                result["RECURSION_REFERENCE_STAGING_KEYS"] = json.dumps({
                    project: roles["reference-stage-writer"]
                    for project, roles in self._reference_staging_credentials.items()
                })
                if self._deliver_reference_download_reader:
                    result["RECURSION_REFERENCE_DOWNLOAD_KEYS"] = json.dumps({
                        project: roles["reference-stage-reader"]
                        for project, roles in self._reference_staging_credentials.items()
                    })
            return result
        if lane not in ("runner", "evaluation", "research"):
            raise PermissionError("Only the existing scoped worker lanes receive storage identities")
        result = self.public_environment()
        if lane == "evaluation" and self._import_credentials:
            result["RECURSION_PYTHON_IMPORT_KEYS"] = json.dumps(self._import_credentials)
        if not self._credentials:
            return result
        roles = {"runner": ("runner",), "evaluation": ("prediction", "cases"), "research": ()}[lane]
        if roles:
            result["RECURSION_PYTHON_ROLE_PROJECT_KEYS"] = json.dumps({
                project: {role: self._credentials[project][role] for role in roles}
                for project in self._credentials
            })
        role = {"evaluation": "manifest-writer", "research": "manifest-reader"}.get(lane)
        if role:
            manifest = {project: self._credentials[project][role] for project in self._credentials
                        if role in self._credentials[project]}
            if manifest:
                result["RECURSION_PYTHON_MANIFEST_KEYS"] = json.dumps(manifest)
        return result


def _valid_roles(roles, *, regular):
    if type(roles) is not dict:
        return False
    granted = set(roles)
    staging = granted & REFERENCE_STAGING_ROLES
    if staging:
        if staging != REFERENCE_STAGING_ROLES or not _REVIEW_ROLES <= granted:
            return False
        granted -= staging
    if "review-feature" in granted:
        if not _REVIEW_ROLES <= granted:
            return False
        rest = granted - _REVIEW_ROLES - {"baseline-writer"}
        if _IMPORT_ROLES <= rest:
            rest -= _IMPORT_ROLES
        execution = _ROLES - _REVIEW_ROLES
        return rest in (set(), execution, execution | _MANIFEST_ROLES) or (regular and rest == _MANIFEST_ROLES)
    return granted == _IMPORT_ROLES or (regular and granted in (
        _ROLES, _ROLES | _MANIFEST_ROLES, _ROLES | _IMPORT_ROLES, _ROLES | _MANIFEST_ROLES | _IMPORT_ROLES,
        _MANIFEST_ROLES, _MANIFEST_ROLES | _IMPORT_ROLES,
    ))


def _safe_projects(doc):
    if (type(doc) is not dict or set(doc) != {"version", "workspace_id", "projects"}
            or type(doc["version"]) is not int or doc["version"] != 1
            or doc["workspace_id"] != REGULAR_WORKSPACE or type(doc["projects"]) is not dict
            or len(doc["projects"]) > 32):
        raise PermissionError("Invalid owner-protected Python credentials registry")
    names, values = set(), set()
    for project, roles in doc["projects"].items():
        parts = project.split("/") if isinstance(project, str) else []
        if (len(parts) not in (1, 2) or any(str(UUID(part)) != part or not UUID(part).int for part in parts)
                or (len(parts) == 2 and parts[0] == REGULAR_WORKSPACE)
                or not _valid_roles(roles, regular=len(parts) == 1)):
            raise PermissionError("Invalid registered Python scope or lane")
        for pair in roles.values():
            if (type(pair) is not list or len(pair) != 2
                    or not all(type(value) is str and 1 <= len(value) <= 128 and value.isprintable()
                               and value.strip() for value in pair)
                    or pair[0] in names or pair[1] in values or pair[0] == pair[1]):
                raise PermissionError("Python storage worker identities must be separate")
            names.add(pair[0])
            values.add(pair[1])
    return doc["projects"]


def build_owner_reference_staging_reader(owner_home, environ, scope, client_factory):
    """Read only the owner's sealed credential, and only for the configured scope."""
    from .scoped_lab_python import _scoped_store

    if type(scope) is not Scope or scope != configured_reference_scope(environ):
        return None
    home = Path(owner_home)
    OwnerPilotReplayStore._safe_directory(home)
    pair = _load(home / _NAME).get(import_scope_key(scope), {}).get("reference-stage-reader")
    return _scoped_store("reference-stage-reader", scope, pair, client_factory) if pair else None


def _load(path):
    try:
        info = OwnerPilotReplayStore._file(path)
    except FileNotFoundError:
        return {}
    if not 0 < info.st_size <= _LIMIT:
        raise PermissionError("Invalid bounded Python storage registry")
    return _safe_projects(json.loads(_dpapi(path.read_bytes(), decrypt=True)))


def _seal(projects):
    document = {"version": 1, "workspace_id": REGULAR_WORKSPACE, "projects": projects}
    _safe_projects(document)
    encoded = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(encoded) > _LIMIT - 1024:
        raise PermissionError("Python storage registry exceeds its fixed bound")
    return _dpapi(encoded)


def _publish(path, sealed):
    new = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with new.open("xb") as stream:
            stream.write(sealed)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            OwnerPilotReplayStore._file(path)
        os.replace(new, path)
    finally:
        if new.exists():
            new.unlink()


def _compose_provision(settings, root, items):
    from .commands import _run_compose

    try:
        # This is the same explicit Compose project and service as storage-init;
        # only the already-running loopback publication may be administered.
        port = _run_compose(settings, root, ["port", "object-store", "9000"], capture=True, timeout=4)
        if port.stdout.strip() != "127.0.0.1:19000":
            raise PermissionError("The existing MinIO Compose service is not on the approved loopback port")
        cached = subprocess.run(
            ["docker", "image", "inspect", f"{settings.compose_project}-storage-init"],
            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4,
        )
        if cached.returncode:
            raise PermissionError("The existing storage bootstrap image is not cached")
        _run_compose(settings, root, [
            "run", "--rm", "--no-deps", "--pull", "never", "-T",
            "--entrypoint", "python", "storage-init", "-c", _BOOTSTRAP_SCRIPT,
        ], input_text=json.dumps(items), capture=True, timeout=24)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Existing MinIO policy reconciliation failed closed (bootstrap timeout)") from None
    except subprocess.CalledProcessError as error:
        phase = next((label for label in ("input", "identity", "policy")
                      if "recursion-storage-bootstrap:" + label in (error.stderr or "").splitlines()), "startup")
        raise RuntimeError(f"Existing MinIO policy reconciliation failed closed ({phase})") from None
    except Exception:
        raise RuntimeError("Existing MinIO policy reconciliation failed closed") from None


def prepare_python_storage_startup(*, root, owner_home, settings, environ, dsn,
                                   discover_connect, approve_scope, provision=None, prepare_baseline_scope=None):
    """Provision only eligible active requests before starting the existing workers.

    approve_scope is a trusted, scoped policy check for approved execution and
    storage requirements. Merely discovering a project never grants anything.
    Archive/ineligible scopes are excluded from worker delivery; revoke old
    IAM identities only through the independently authorized operator path.
    """
    flags = ("RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT", "RECURSION_ENABLE_PHASE1_PYTHON")
    if not all(environ.get(key) == "1" for key in flags):
        return None  # launcher may retain its existing manual mode
    configured = explicit_python_scopes(environ)
    regular_enabled = environ.get("RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON") == "1"
    if not regular_enabled and not configured:
        return None
    if not callable(discover_connect) or not callable(approve_scope):
        raise PermissionError("Automatic project MinIO startup requires an independent eligibility policy")
    if prepare_baseline_scope is not None and not callable(prepare_baseline_scope):
        raise TypeError("Expected an exact scoped baseline setup authorization callback")
    if provision is not None and not callable(provision):
        raise TypeError("Expected the trusted one-shot storage bootstrap adapter")
    root = Path(root).resolve(strict=True)
    local = root / ".local"
    home = Path(owner_home)
    OwnerPilotReplayStore._safe_directory(local)
    OwnerPilotReplayStore._safe_directory(home)
    if not home.resolve(strict=True).is_relative_to(local):
        raise PermissionError("Python worker secrets must remain in the existing owner-local launcher directory")
    path = home / _NAME
    lock = home / (_NAME + ".lock")
    try:
        with lock.open("xb") as stream:
            stream.write(str(os.getpid()).encode("ascii"))
    except FileExistsError:
        raise PermissionError(
            "A Python storage commissioning lock is present; no IAM commands ran. "
            "If startup was interrupted, verify its launcher and storage-init helper have exited "
            "before archiving the stale lock from the owner-local launcher directory."
        ) from None
    try:
        projects = _load(path)
        current = {}
        legacy_projects = set()
        commissioned_scopes = set()
        imports = {}
        staging_credentials = {}
        baseline = {}
        review_cases = {}
        review_features = {}
        next_registry = dict(projects)
        items = []
        work = 0
        seen = set()
        manifest_exchange = environ.get("RECURSION_ENABLE_EXECUTION_MANIFEST_PUBLICATION") == "1"
        development_import = environ.get("RECURSION_ENABLE_NUMERIC_IMPORT") == "1"
        staging_scope = configured_reference_scope(environ)
        exact = active_exact_python_scopes(discover_connect, configured, dsn=dsn)
        regular_scopes = discover_regular_python_projects(discover_connect, environ, dsn=dsn) if regular_enabled else ()
        extra_scopes = additional_import_scopes(discover_connect, environ, dsn=dsn) if environ.get("RECURSION_NUMERIC_IMPORT_WORKSPACES") else ()
        import_workspaces = {item.strip() for item in environ.get("RECURSION_NUMERIC_IMPORT_WORKSPACES", "").split(",")}
        for scope in chain(sorted(exact, key=import_scope_key), regular_scopes, extra_scopes):
            if type(scope) is not Scope:
                continue
            regular = str(scope.workspace_id) == REGULAR_WORKSPACE
            explicit = scope in exact
            import_project = development_import and (regular or str(scope.workspace_id) in import_workspaces)
            if not regular and not import_project and not explicit:
                continue
            project = import_scope_key(scope)
            if project in seen:
                continue
            seen.add(project)
            execution = (regular or explicit) and approve_scope(scope) is True
            pre_run = ((regular or explicit) and manifest_exchange and prepare_baseline_scope is not None
                       and prepare_baseline_scope(scope) is True)
            baseline_role = "baseline-writer" if explicit else "manifest-writer"
            grants = [grant for grant in python_project_grants(
                scope, manifest_exchange=(regular or explicit) and manifest_exchange, development_import=import_project,
                explicit=explicit, reference_staging=explicit and scope == staging_scope)
                if ((execution and grant.role in _ROLES | _MANIFEST_ROLES)
                    or grant.role in _IMPORT_ROLES
                    or (explicit and grant.role in _REVIEW_ROLES)
                    or (explicit and scope == staging_scope and grant.role in REFERENCE_STAGING_ROLES)
                    or (pre_run and (grant.role == baseline_role if explicit else grant.role in _MANIFEST_ROLES)))]
            roles = dict(projects.get(project, {}))
            missing = [grant for grant in grants if grant.role not in roles]
            if (missing and work < MAX_PROJECTS_PER_PASS and len(items) + len(missing) <= 20
                    and (project in next_registry or len(next_registry) < 32)):
                for grant in missing:
                    # Never overwrite or expand existing/legacy identities.
                    name, secret = "rp-" + secrets.token_hex(15), secrets.token_hex(24)
                    roles[grant.role] = [name, secret]
                    items.append({"access_key": name, "secret_key": secret, "policy": grant.policy()})
                next_registry[project] = roles
                work += 1
            execution_roles = _ROLES | _MANIFEST_ROLES if explicit and manifest_exchange else _ROLES
            if execution and execution_roles.issubset(roles):
                current[project] = roles
                if explicit:
                    commissioned_scopes.add(f"{scope.workspace_id}/{scope.project_id}")
                else:
                    legacy_projects.add(project)
            if import_project and _IMPORT_ROLES.issubset(roles):
                imports[project] = {role: roles[role] for role in sorted(_IMPORT_ROLES)}
            if explicit and scope == staging_scope and REFERENCE_STAGING_ROLES <= roles.keys():
                staging_credentials[project] = {role: roles[role] for role in REFERENCE_STAGING_ROLES}
            if pre_run and baseline_role in roles:
                baseline[project] = roles[baseline_role]
            if explicit and _REVIEW_ROLES.issubset(roles):
                review_cases[project] = roles["cases"]
                review_features[project] = roles["review-feature"]
        if items:
            sealed = _seal(next_registry)
            action = provision or _compose_provision
            try:
                action(settings, root, items)
                _publish(path, sealed)
            except RuntimeError:
                if provision is None:
                    raise
                raise RuntimeError("Could not commission and deliver scoped Python storage identities") from None
            except Exception:
                # No worker slice escapes if either IAM or atomic owner delivery fails.
                # A disconnected one-shot command may leave an orphaned unusable key;
                # never guess by removing an externally existing identity.
                raise RuntimeError("Could not commission and deliver scoped Python storage identities") from None
        ready = PythonStorageStartup(tuple(sorted(legacy_projects)), current, _import_credentials=imports,
                                     _baseline_credentials=baseline, _review_case_credentials=review_cases,
                                     _review_feature_credentials=review_features,
                                     commissioned_scopes=tuple(sorted(commissioned_scopes)),
                                     _reference_staging_credentials=staging_credentials,
                                     _deliver_reference_download_reader=(
                                         staging_scope is not None
                                         and environ.get("RECURSION_REFERENCE_DOWNLOAD_PROJECT_SCOPE")
                                         == f"{staging_scope.workspace_id}/{staging_scope.project_id}"
                                     ))
        if environ.get("RECURSION_ENABLE_PYTHON_HOT_STORAGE") == "1":
            from .python_storage_live import publish_owner_python_roles

            public, workers = publish_owner_python_roles(home, ready, _publish)
            return replace(ready, hot_public=public, _hot_workers=workers)
        return ready
    finally:
        lock.unlink()
