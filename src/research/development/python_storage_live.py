"""Show only one role's share of an atomic owner-published Python storage generation."""
from base64 import b64decode, b64encode
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import secrets
from time import time
from uuid import UUID

from .pilot_replay_store import OwnerPilotReplayStore, _dpapi


_WORKER_LANES = ("runner", "evaluation", "research")
_LANES = (*_WORKER_LANES, "api")
_GEN = re.compile(r"^[0-9a-f]{32}$")
_KEY = re.compile(r"^[0-9a-f]{64}$")
_FILE = "regular-python-live.json"
_ENTROPY = "regular-python-live.dpapi"
_FILE_MAX = 192 * 1024
_ROLE_LIMIT = 48 * 1024
_TTL_SECONDS = 60


def _crypt(data, key, *, decrypt=False):
    """Use the existing Windows owner boundary plus per-lane DPAPI entropy."""
    if os.name != "nt" or len(key) != 32 or not 0 < len(data) <= _ROLE_LIMIT:
        raise PermissionError("Invalid Windows Python storage envelope")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    source, extra = ctypes.create_string_buffer(data), ctypes.create_string_buffer(key)
    inbound, entropy = Blob(len(data), ctypes.addressof(source)), Blob(len(key), ctypes.addressof(extra))
    outcome = Blob()
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), wintypes.LPWSTR, ctypes.POINTER(Blob), ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(inbound), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(outcome)):
        raise PermissionError("Python storage role could not open its own generation")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    try:
        if not 0 < outcome.size <= _ROLE_LIMIT:
            raise PermissionError("Python storage role generation exceeded its bound")
        return ctypes.string_at(outcome.data, outcome.size)
    finally:
        kernel.LocalFree(outcome.data)


def _data(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def _read(path, maximum):
    OwnerPilotReplayStore._safe_directory(path.parent)
    info = OwnerPilotReplayStore._file(path)
    if not 0 < info.st_size <= maximum:
        raise PermissionError("Invalid bounded Python storage generation")
    return path.read_bytes()


def _projects(raw):
    if (type(raw) is not list or len(raw) > 32 or len(set(raw)) != len(raw)
            or any(type(value) is not str or not UUID(value).int or str(UUID(value)) != value for value in raw)):
        raise PermissionError("Invalid bounded project list")
    return tuple(raw)


def _scopes(raw):
    from .python_commissioning import _exact_scopes

    _exact_scopes(raw)
    return tuple(raw)


def _credentials_for_owner(home, publish):
    path = home / _ENTROPY
    try:
        owners = json.loads(_dpapi(_read(path, 8192), decrypt=True))
    except FileNotFoundError:
        owners = {lane: secrets.token_hex(32) for lane in _LANES}
        publish(path, _dpapi(_data(owners)))
    if (type(owners) is dict and set(owners) == set(_WORKER_LANES)
            and all(type(value) is str and _KEY.fullmatch(value) for value in owners.values())
            and len(set(owners.values())) == len(_WORKER_LANES)):
        owners["api"] = secrets.token_hex(32)
        publish(path, _dpapi(_data(owners)))
    if (type(owners) is not dict or set(owners) != set(_LANES) or
            not all(type(value) is str and _KEY.fullmatch(value) for value in owners.values()) or
            len(set(owners.values())) != len(_LANES)):
        raise PermissionError("Invalid owner credential generations")
    return owners


def publish_owner_python_roles(home, startup, publish):
    """Call only from the existing trusted launcher, under its enrollment lock."""
    home = Path(home)
    owners = _credentials_for_owner(home, publish)
    path = home / _FILE
    public = {"RECURSION_PYTHON_HOT_STORAGE_FILE": str(path)}
    workers = {lane: public | {"RECURSION_PYTHON_HOT_STORAGE_ENTROPY": owners[lane]} for lane in _LANES}
    now = int(time())
    try:
        latest = _packet(public)
    except (OSError, PermissionError, ValueError, TypeError, KeyError):
        latest = None
    if (latest and latest["projects"] == list(startup.projects)
            and latest["scopes"] == list(startup.commissioned_scopes)
            and latest["valid_until"] > now + 30 and all(
                hot_python_role_environment(workers[lane], lane) == startup.worker_environment(lane) for lane in _LANES
            )):
        return public, workers
    generation = secrets.token_hex(16)
    valid_until = now + _TTL_SECONDS
    project_ids = list(startup.projects)
    scope_ids = list(startup.commissioned_scopes)
    for_lane = {}
    for lane in _LANES:
        payload = {"generation": generation, "lane": lane, "projects": project_ids, "scopes": scope_ids,
                   "valid_until": valid_until, "environment": startup.worker_environment(lane)}
        for_lane[lane] = b64encode(_crypt(_data(payload), bytes.fromhex(owners[lane]))).decode("ascii")
    body = _data({"version": 2, "generation": generation, "projects": project_ids, "scopes": scope_ids,
                  "valid_until": valid_until, "slices": for_lane})
    if len(body) > _FILE_MAX:
        raise PermissionError("Python storage generation exceeds its fixed bound")
    publish(path, body)
    return public, workers


def _packet(environ):
    raw = environ.get("RECURSION_PYTHON_HOT_STORAGE_FILE")
    if type(raw) is not str or not raw or len(raw) > 512:
        raise PermissionError("Invalid Python storage generation path")
    path = Path(raw)
    if not path.is_absolute() or path.name != _FILE:
        raise PermissionError("Unrecognized Python storage generation path")
    packet = json.loads(_read(path, _FILE_MAX))
    if (type(packet) is not dict or set(packet) != {"version", "generation", "projects", "scopes", "valid_until", "slices"}
            or type(packet["version"]) is not int or packet["version"] != 2
            or type(packet["valid_until"]) is not int or not 0 < packet["valid_until"] - int(time()) <= _TTL_SECONDS
            or type(packet["generation"]) is not str or not _GEN.fullmatch(packet["generation"])
            or type(packet["slices"]) is not dict or set(packet["slices"]) != set(_LANES)):
        raise PermissionError("Invalid Python storage generation")
    _projects(packet["projects"])
    _scopes(packet["scopes"])
    return packet


def public_hot_python_readiness(environ):
    """Read legacy and exact readiness metadata from the same generation."""
    if "RECURSION_PYTHON_HOT_STORAGE_FILE" not in environ:
        return None
    try:
        packet = _packet(environ)
        return _projects(packet["projects"]), _scopes(packet["scopes"])
    except (OSError, PermissionError, ValueError, TypeError, KeyError):
        return (), ()


def public_hot_python_projects(environ):
    """Only unprivileged regular project IDs, never any credential slice."""
    readiness = public_hot_python_readiness(environ)
    return readiness[0] if readiness is not None else None


def public_hot_python_scopes(environ):
    """Exact, fully qualified project readiness metadata from the active generation."""
    readiness = public_hot_python_readiness(environ)
    return readiness[1] if readiness is not None else None


def hot_python_role_environment(environ, lane):
    """None means no hot mode; invalid/absent generation in hot mode is empty."""
    if "RECURSION_PYTHON_HOT_STORAGE_FILE" not in environ:
        return None
    try:
        key = environ.get("RECURSION_PYTHON_HOT_STORAGE_ENTROPY")
        if lane not in _LANES or type(key) is not str or not _KEY.fullmatch(key):
            return {}
        packet = _packet(environ)
        encrypted = b64decode(packet["slices"][lane], validate=True)
        decoded = json.loads(_crypt(encrypted, bytes.fromhex(key), decrypt=True))
        if (type(decoded) is not dict or set(decoded) != {"generation", "lane", "projects", "scopes", "valid_until", "environment"}
                or decoded["valid_until"] != packet["valid_until"] or decoded["generation"] != packet["generation"] or decoded["lane"] != lane
                or decoded["projects"] != packet["projects"] or decoded["scopes"] != packet["scopes"]
                or type(decoded["environment"]) is not dict):
            return {}
        values = decoded["environment"]
        if lane == "api":
            return values if (set(values) <= {"RECURSION_PYTHON_REVIEW_FEATURE_KEYS", "RECURSION_REFERENCE_STAGING_KEYS", "RECURSION_REFERENCE_DOWNLOAD_KEYS"}
                              and all(type(value) is str for value in values.values())) else {}
        permitted = {"RECURSION_ENABLE_PHASE1_PYTHON", "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON",
                     "RECURSION_REGULAR_PYTHON_PROJECTS", "RECURSION_PYTHON_COMMISSIONED_PROJECT_SCOPES"}
        if lane in ("runner", "evaluation"):
            permitted.add("RECURSION_PYTHON_ROLE_PROJECT_KEYS")
        if lane == "evaluation":
            permitted.add("RECURSION_PYTHON_IMPORT_KEYS")
        if lane in ("evaluation", "research"):
            permitted.add("RECURSION_PYTHON_MANIFEST_KEYS")
        if (not set(values) <= permitted or any(type(value) is not str for value in values.values()) or
                json.loads(values.get("RECURSION_REGULAR_PYTHON_PROJECTS", "[]")) != packet["projects"] or
                json.loads(values.get("RECURSION_PYTHON_COMMISSIONED_PROJECT_SCOPES", "[]")) != packet["scopes"]):
            return {}
        return values
    except (OSError, PermissionError, ValueError, TypeError, KeyError):
        return {}
