"""Platform process identity and liveness checks.

A pid alone is never trusted — operating systems reuse pids. Identity is
pid + an opaque creation-time token captured at spawn:

- Linux: ``/proc/<pid>/stat`` field 22 (start time in jiffies since boot).
- Windows: ``GetProcessTimes`` creation FILETIME via
  OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION).

If the token cannot be read we say so (``UNKNOWN``) rather than guessing;
callers must never signal a process whose state is UNKNOWN or MISMATCH.
"""

from __future__ import annotations

import os
import subprocess
import sys
from enum import StrEnum


class Probe(StrEnum):
    RUNNING = "running"  # pid alive and identity token matches the record
    NOT_RUNNING = "not_running"  # pid is gone; the record is stale
    MISMATCH = "mismatch"  # pid alive but belongs to a different process (reuse)
    UNKNOWN = "unknown"  # cannot verify; treat as untouchable


def pid_exists(pid: int) -> bool:
    if sys.platform == "win32":
        alive, _ = _win_query(pid)
        return alive
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive but owned by someone else
    return True


def process_create_time(pid: int) -> int | None:
    """Opaque identity token for pid, or None if it cannot be determined."""
    if sys.platform == "win32":
        _, create_time = _win_query(pid)
        return create_time
    return _proc_stat_start_time(pid)


def _proc_stat_start_time(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    # comm (field 2) may contain spaces/parens; fields resume after the last ')'
    rparen = data.rfind(b")")
    if rparen < 0:
        return None
    fields = data[rparen + 2 :].split()
    if len(fields) <= 19:
        return None
    try:
        return int(fields[19])  # field 22 overall: starttime in jiffies
    except ValueError:
        return None


_STILL_ACTIVE = 259


def _win_query(pid: int) -> tuple[bool, int | None]:
    """(still_active, create_time) — OpenProcess alone is not proof of life:
    a dead process stays queryable while any handle to it remains open."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False, None
    try:
        code = wintypes.DWORD()
        alive = bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == _STILL_ACTIVE
        times = (wintypes.FILETIME * 4)()
        create_time = None
        if kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)):
            create_time = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return alive, create_time
    finally:
        kernel32.CloseHandle(handle)


def probe_process(pid: int, create_time: int | None) -> Probe:
    """Verify whether pid is still the same process we recorded."""
    if not pid_exists(pid):
        return Probe.NOT_RUNNING
    now = process_create_time(pid)
    if now is None or create_time is None:
        return Probe.UNKNOWN
    return Probe.RUNNING if now == create_time else Probe.MISMATCH


def spawn_detached(argv: list[str], *, env: dict[str, str], cwd: str | None, stdout_handle) -> subprocess.Popen:
    """Spawn a service process that survives the CLI's exit.

    POSIX: start_new_session detaches from our session/process group.
    Windows: DETACHED_PROCESS (no console) + CREATE_NEW_PROCESS_GROUP.
    stdin is /dev/null; stdout+stderr go to an already-open log file —
    never a pipe, so nothing can block once we exit.
    """
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": stdout_handle,
        "stderr": subprocess.STDOUT,
        "env": env,
        "cwd": cwd,
    }
    if sys.platform == "win32":
        # DETACHED_PROCESS alone still inherits the launching terminal's job
        # object — closing that terminal would kill the tree. BREAKAWAY
        # escapes kill-on-close teardown; if the job forbids breakaway the
        # spawn raises and we retry without it.
        detached = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(argv, creationflags=detached | 0x01000000, **kwargs)
        except OSError:
            kwargs["creationflags"] = detached
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)
