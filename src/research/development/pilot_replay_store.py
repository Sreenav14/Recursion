"""Same-Windows-user encrypted storage for sanitized pilot replays. No service/API."""

import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from threading import Lock
from time import time

_MAX_RECORD_BYTES = 48 * 1024
_MAX_TOTAL_BYTES = 2 * 1024 * 1024
_EXPIRY_SECONDS = 7 * 24 * 60 * 60
_NAME = re.compile(r"^[a-f0-9]{64}\.dpapi$")
_OPERATION = re.compile(r"^[a-f0-9-]{36}:[a-f0-9]{48}$")


def _dpapi(data, *, decrypt=False):
    if os.name != "nt":
        raise PermissionError("Pilot replay storage requires the Windows owner account")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    inbound = Blob(len(data), ctypes.addressof(source))
    outcome = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), wintypes.LPWSTR, ctypes.POINTER(Blob),
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(inbound), None, None, None, None, 1, ctypes.byref(outcome)):
        raise PermissionError("Current-user replay encryption or decryption failed")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    try:
        if not 0 < outcome.size <= _MAX_RECORD_BYTES:
            raise ValueError("Encrypted replay exceeded the record cap")
        return ctypes.string_at(outcome.data, outcome.size)
    finally:
        kernel.LocalFree(outcome.data)


class OwnerPilotReplayStore:
    """Private, git-ignored .local storage; use from the trusted launcher only."""

    def __init__(self, repo_root):
        if os.name != "nt":
            raise PermissionError("Replay storage is Windows-owner only")
        root = Path(repo_root).resolve(strict=True)
        local = root / ".local"
        self.path = local / "architecture-response-replays"
        self._safe_directory(local)
        self.path.mkdir(exist_ok=True)
        self._safe_directory(self.path)
        self._lock = Lock()

    @staticmethod
    def _safe_directory(path):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or path.is_symlink()
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise PermissionError("Replay directory may not redirect storage")

    @staticmethod
    def _file(path):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise PermissionError("Replay records must be regular private files")
        return info

    def prune(self):
        """Drop expired records of this store only; never recurse."""
        self._safe_directory(self.path.parent)
        self._safe_directory(self.path)
        total = 0
        for path in self.path.iterdir():
            if not _NAME.fullmatch(path.name):
                continue
            info = self._file(path)
            if info.st_mtime < time() - _EXPIRY_SECONDS:
                path.unlink()
            else:
                total += info.st_size
        return total

    def write(self, operation, packet):
        if type(operation) is not str or not _OPERATION.fullmatch(operation):
            raise ValueError("Invalid scoped replay operation")
        encoded = json.dumps({"operation": operation, "response": packet}, sort_keys=True,
                             separators=(",", ":"), ensure_ascii=True).encode("ascii")
        if len(encoded) > _MAX_RECORD_BYTES - 1024:
            return False
        sealed = _dpapi(encoded)
        with self._lock:
            if self.prune() + len(sealed) > _MAX_TOTAL_BYTES:
                return False
            dest = self.path / (sha256(operation.encode("ascii")).hexdigest() + ".dpapi")
            with dest.open("xb") as stream:
                stream.write(sealed)
        return True

    def read(self, operation):
        if type(operation) is not str or not _OPERATION.fullmatch(operation):
            raise ValueError("Invalid scoped replay operation")
        with self._lock:
            self.prune()
            path = self.path / (sha256(operation.encode("ascii")).hexdigest() + ".dpapi")
            if not 0 < self._file(path).st_size <= _MAX_RECORD_BYTES:
                raise ValueError("Invalid encrypted replay size")
            with path.open("rb") as stream:
                data = stream.read(_MAX_RECORD_BYTES + 1)
            if len(data) > _MAX_RECORD_BYTES:
                raise ValueError("Invalid encrypted replay size")
        result = json.loads(_dpapi(data, decrypt=True))
        if result["operation"] != operation:
            raise PermissionError("Encrypted replay belongs to another operation")
        return result["response"]
