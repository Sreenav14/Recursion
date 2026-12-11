"""Safe local process supervision with PID-reuse protection."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Mapping, Sequence


@dataclass(frozen=True)
class ManagedProcessRecord:
    name: str
    pid: int
    create_time: int | None
    command: list[str]
    cwd: str
    log_path: str
    started_at: str


def process_create_time(pid: int) -> int | None:
    """Return a platform-specific immutable process start timestamp, or None if dead."""
    if pid <= 0:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None
            if exit_code.value != STILL_ACTIVE:
                return None
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            if not kernel32.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                return None
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.is_file():
        try:
            raw = stat_file.read_text(encoding="utf-8", errors="ignore")
            rparen = raw.rfind(")")
            if rparen != -1:
                fields = raw[rparen + 2 :].split()
                if len(fields) > 19:
                    # kill(pid, 0) also succeeds for exited children awaiting reaping.
                    if fields[0] in {"Z", "X"}:
                        return None
                    return int(fields[19])
        except (OSError, ValueError):
            return None
    return 1


def is_owned_process_alive(record: ManagedProcessRecord) -> tuple[bool, str]:
    """Return (alive, status_reason) guarding against stale PIDs and PID reuse."""
    observed = process_create_time(record.pid)
    if observed is None:
        return False, "stopped"
    if record.create_time is not None and observed != record.create_time:
        return False, "pid_reused"
    return True, "running"


def load_supervisor_state(base_dir: Path) -> dict[str, ManagedProcessRecord]:
    state_file = base_dir / "state.json"
    if not state_file.is_file():
        return {}
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    processes = payload.get("processes", {})
    if not isinstance(processes, dict):
        return {}
    records: dict[str, ManagedProcessRecord] = {}
    for name, item in processes.items():
        if not isinstance(item, dict):
            continue
        try:
            records[name] = ManagedProcessRecord(
                name=str(item["name"]),
                pid=int(item["pid"]),
                create_time=int(item["create_time"]) if item.get("create_time") is not None else None,
                command=[str(part) for part in item.get("command", [])],
                cwd=str(item.get("cwd", "")),
                log_path=str(item.get("log_path", "")),
                started_at=str(item.get("started_at", "")),
            )
        except (KeyError, TypeError, ValueError):
            continue
    return records


def save_supervisor_state(
    base_dir: Path,
    *,
    compose_project: str,
    records: Mapping[str, ManagedProcessRecord],
) -> None:
    base_dir.mkdir(parents=True, exist_ok=True)
    state_file = base_dir / "state.json"
    payload = {
        "compose_project": compose_project,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "processes": {name: asdict(record) for name, record in records.items()},
    }
    encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    tmp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=base_dir, delete=False
        ) as stream:
            tmp_path = Path(stream.name)
            stream.write(encoded)
        for attempt in range(10):
            try:
                tmp_path.replace(state_file)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.02 * (attempt + 1))
            except OSError as error:
                if getattr(error, "winerror", None) not in (5, 32) or attempt == 9:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def spawn_managed_process(
    name: str,
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    log_dir: Path,
) -> tuple[subprocess.Popen[bytes], ManagedProcessRecord]:
    """Start a child process in its own group and log stdout/stderr to log_dir."""
    log_dir.mkdir(parents=True, exist_ok=True)
    safe_name = name.replace(":", "-").replace("/", "-")
    log_path = log_dir / f"{safe_name}.log"
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        kwargs["startupinfo"] = startupinfo
    else:
        kwargs["start_new_session"] = True
    log_stream = log_path.open("ab")
    try:
        header = f"\n=== [{datetime.now(timezone.utc).isoformat()}] starting {name} ===\n".encode("utf-8")
        log_stream.write(header)
        log_stream.flush()
        proc = subprocess.Popen(
            list(command),
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            **kwargs,  # type: ignore[arg-type]
        )
    finally:
        log_stream.close()

    create_time = process_create_time(proc.pid)
    record = ManagedProcessRecord(
        name=name,
        pid=proc.pid,
        create_time=create_time,
        command=[str(part) for part in command],
        cwd=str(cwd),
        log_path=str(log_path),
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    return proc, record


def _list_windows_process_table() -> list[tuple[int, int]]:
    """Return (pid, ppid) pairs on Windows using Toolhelp32 without CIM/WMI."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return []
    pairs: list[tuple[int, int]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            pairs.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return pairs


def snapshot_owned_descendants(root_pid: int, root_create_time: int | None) -> list[tuple[int, int | None]]:
    """Collect descendant (pid, create_time) pairs spawned at or after root_create_time."""
    if root_pid <= 0:
        return []
    if os.name == "nt":
        children_by_ppid: dict[int, list[int]] = {}
        for pid, ppid in _list_windows_process_table():
            if pid > 0 and ppid > 0 and pid != ppid:
                children_by_ppid.setdefault(ppid, []).append(pid)
    else:
        children_by_ppid = {}
        try:
            res = subprocess.run(
                ["ps", "-eo", "pid=,ppid="],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                        pid_val, ppid_val = int(parts[0]), int(parts[1])
                        if pid_val > 0 and ppid_val > 0 and pid_val != ppid_val:
                            children_by_ppid.setdefault(ppid_val, []).append(pid_val)
        except (OSError, subprocess.TimeoutExpired):
            return []

    descendants: list[tuple[int, int | None]] = []
    seen = {root_pid}
    queue = [root_pid]
    while queue:
        parent = queue.pop(0)
        for child_pid in children_by_ppid.get(parent, ()):
            if child_pid in seen:
                continue
            seen.add(child_pid)
            child_ct = process_create_time(child_pid)
            if child_ct is None:
                continue
            if os.name == "nt" and root_create_time is not None and child_ct < root_create_time:
                continue
            descendants.append((child_pid, child_ct))
            queue.append(child_pid)
    return descendants


def _is_verified_pid_alive(pid: int, expected_create_time: int | None) -> bool:
    observed = process_create_time(pid)
    if observed is None:
        return False
    if expected_create_time is not None and observed != expected_create_time:
        return False
    return True


def _terminate_verified_windows_process(pid: int, expected_create_time: int | None) -> bool:
    """Atomically verify PID creation time on an open handle and terminate it."""
    if os.name != "nt" or pid <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    PROCESS_TERMINATE = 0x0001
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(
        PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
        False,
        int(pid),
    )
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != STILL_ACTIVE:
            return False
        if expected_create_time is not None:
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            if not kernel32.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                return False
            observed = (created.dwHighDateTime << 32) | created.dwLowDateTime
            if observed != expected_create_time:
                return False
        terminated = bool(kernel32.TerminateProcess(handle, 1))
        if terminated:
            kernel32.WaitForSingleObject(handle, 2000)
        return terminated
    finally:
        kernel32.CloseHandle(handle)


class ForegroundProcessJob:
    """Windows Job Object with KILL_ON_JOB_CLOSE for foreground `research dev up`."""

    def __init__(self) -> None:
        self._handle: int | None = None
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        JobObjectExtendedLimitInformation = 9

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(handle)
            return
        self._handle = int(handle)

    def assign(self, pid: int) -> bool:
        if os.name != "nt" or not self._handle or pid <= 0:
            return False
        import ctypes

        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        kernel32 = ctypes.windll.kernel32
        proc_handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, int(pid))
        if not proc_handle:
            return False
        try:
            return bool(kernel32.AssignProcessToJobObject(self._handle, proc_handle))
        finally:
            kernel32.CloseHandle(proc_handle)

    def close(self) -> None:
        if os.name == "nt" and self._handle:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None


def stop_managed_process(record: ManagedProcessRecord, *, grace_seconds: float = 5.0) -> str:
    """Stop a verified owned process and its descendants gracefully, refusing if PID was reused."""
    alive, reason = is_owned_process_alive(record)
    if not alive:
        return reason

    descendants = snapshot_owned_descendants(record.pid, record.create_time)
    signal_sent = False
    if os.name == "nt":
        # Child processes run in their own isolated hidden console (CREATE_NEW_CONSOLE),
        # so do not broadcast console control events; terminate verified owned PIDs directly.
        signal_sent = False
    else:
        try:
            os.killpg(os.getpgid(record.pid), signal.SIGTERM)
            signal_sent = True
        except OSError:
            try:
                os.kill(record.pid, signal.SIGTERM)
                signal_sent = True
            except OSError:
                signal_sent = False

    tracked: list[tuple[int, int | None]] = [(record.pid, record.create_time), *descendants]

    def _any_tracked_alive() -> bool:
        return any(_is_verified_pid_alive(pid, ct) for pid, ct in tracked)

    if signal_sent:
        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline:
            if not _any_tracked_alive():
                return "stopped"
            time.sleep(0.15)

        if not _any_tracked_alive():
            return "stopped"

    # Force-terminate only verified owned processes (leaves first, then root), never reused PIDs.
    if os.name == "nt":
        for child_pid, child_ct in reversed(descendants):
            _terminate_verified_windows_process(child_pid, child_ct)
        _terminate_verified_windows_process(record.pid, record.create_time)
    else:
        try:
            os.killpg(os.getpgid(record.pid), signal.SIGKILL)
        except OSError:
            pass
        for child_pid, child_ct in reversed(descendants):
            if _is_verified_pid_alive(child_pid, child_ct):
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except OSError:
                    pass
        if _is_verified_pid_alive(record.pid, record.create_time):
            try:
                os.kill(record.pid, signal.SIGKILL)
            except OSError:
                pass
    return "terminated"


def tail_file(path: Path, lines: int = 80) -> list[str]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    return all_lines[-lines:] if lines > 0 else all_lines
