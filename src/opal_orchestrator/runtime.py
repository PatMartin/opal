"""Runtime inspection: probe recorded processes and prune stale records."""

from __future__ import annotations

from pathlib import Path

from opal_orchestrator.paths import state_dir
from opal_orchestrator.process import Probe, probe_process, process_create_time
from opal_orchestrator.services import SERVICES
from opal_orchestrator.state import RuntimeRecord, State, save_state


def server_pid_file(name: str, cwd: str | None) -> Path:
    """Where the service records its real server pid.

    listen/say/think honor a PID_FILE env var we point under the state
    dir; look always writes logs/opal_look.pid relative to its own cwd.
    """
    if SERVICES[name].pid_env:
        return state_dir() / "pids" / f"{name}.pid"
    return Path(cwd or ".") / "logs" / "opal_look.pid"


def probe_target(rec: RuntimeRecord) -> tuple[int, int | None]:
    """(pid, create_time) identifying the serving process.

    Prefers the service's own pidfile pid (the real server) over the
    spawned launcher pid — they differ on Windows where venv python.exe
    is a shim that re-execs the interpreter.
    """
    if rec.server_pid is not None:
        return rec.server_pid, rec.server_create_time
    return rec.pid, rec.create_time


def probe_record(record) -> Probe:
    pid, create_time = probe_target(record)
    return probe_process(pid, create_time)


def adopt_server_pid(name: str, rec: RuntimeRecord) -> bool:
    """Late-bind the real server pid from the service's pidfile.

    Services write pidfiles when the app starts serving, which can be
    seconds after spawn — too slow to rely on at launch time. Returns
    True when the record changed.
    """
    if rec.server_pid is not None:
        return False
    try:
        pid = int(server_pid_file(name, rec.cwd).read_text().strip())
    except (OSError, ValueError):
        return False
    if pid == rec.pid:
        return False
    rec.server_pid = pid
    rec.server_create_time = process_create_time(pid)
    return True


def refresh(state: State) -> dict[str, tuple[Probe, RuntimeRecord]]:
    """Probe every recorded service; prune NOT_RUNNING/MISMATCH records.

    Callers hold the opal lock when mutation is possible. Returns
    ``name -> (probe, record)`` for every service that had a record,
    including pruned ones so callers can still report what they saw.
    UNKNOWN records are kept: we may be able to verify them later, and we
    never want to forget a process we might own.
    """
    results: dict[str, tuple[Probe, RuntimeRecord]] = {}
    stale: list[str] = []
    adopted = False
    for name, record in state.records.items():
        adopted |= adopt_server_pid(name, record)
        result = probe_record(record)
        results[name] = (result, record)
        if result in (Probe.NOT_RUNNING, Probe.MISMATCH):
            stale.append(name)
    if stale:
        for name in stale:
            state.records.pop(name, None)
        save_state(state)
    elif adopted:
        save_state(state)
    return results
