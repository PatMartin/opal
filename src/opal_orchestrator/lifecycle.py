"""Service lifecycle: start, stop, and restart of managed services."""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from opal_orchestrator.config import ServiceConfig
from opal_orchestrator.paths import logs_dir, state_dir
from opal_orchestrator.process import Probe, probe_process, process_create_time, spawn_detached
from opal_orchestrator.readiness import READINESS_TIMEOUT_SECONDS, check_readiness
from opal_orchestrator.runtime import adopt_server_pid, probe_target, refresh, server_pid_file
from opal_orchestrator.services import SERVICES
from opal_orchestrator.state import RuntimeRecord, State, load_state, new_record, save_state

# Bounded window during which an immediate crash is still attributed to
# the launch itself. Longer-term health is probed separately (readiness).
STARTUP_GRACE_SECONDS = 2.0

# Shutdown escalation: POSIX first SIGTERMs the whole process group, then
# escalates to SIGKILL after this grace period. Windows has no graceful
# channel for detached console processes, so taskkill /T /F is immediate.
STOP_GRACE_SECONDS = 10.0
KILL_GRACE_SECONDS = 5.0


@dataclass
class OpResult:
    ok: bool
    message: str


StartResult = OpResult


def port_in_use(host: str, port: int, timeout: float = 0.5) -> bool:
    """Advisory precheck: True if host:port already looks bound.

    This races by nature — a port free now can be taken before the child
    binds — so callers treat False as 'probably free', never a guarantee.
    """
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False  # unresolvable host; the child's own bind will report it
    for family, socktype, proto, _, addr in infos:
        try:
            with socket.socket(family, socktype, proto) as sock:
                sock.settimeout(timeout)
                sock.bind(addr)
        except OSError:
            return True
    return False


def _tail(path: Path, lines: int = 10) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    tail = data.splitlines()[-lines:]
    return "\n".join(line.decode("utf-8", "replace") for line in tail)


def _read_server_pid(pid_file: Path) -> tuple[int | None, int | None]:
    """Read the service-reported server pid and capture its identity token."""
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return None, None
    return pid, process_create_time(pid)


def start_service(name: str, svc: ServiceConfig, *, config_dir: Path, port_override: int | None = None) -> StartResult:
    """Start one configured service in the background. Caller holds the lock."""
    state = load_state(state_dir())
    probes = refresh(state)
    probe, rec = probes.get(name, (None, None))
    port = port_override if port_override is not None else svc.port

    if probe == Probe.RUNNING:
        if port_override is not None and port_override != rec.port:
            return StartResult(
                False,
                f"{name}: already running on {rec.host}:{rec.port} (pid {rec.pid}); "
                "stop it or use 'opal service restart' to change ports",
            )
        return StartResult(True, f"{name}: already running (pid {rec.pid}, {rec.host}:{rec.port})")
    if probe == Probe.UNKNOWN:
        return StartResult(
            False,
            f"{name}: a recorded process (pid {rec.pid}) exists but cannot be verified; "
            "refusing to start a duplicate — check 'opal service status' and stop it manually if needed",
        )

    if port_in_use(svc.host, port):
        return StartResult(
            False,
            f"{name}: {svc.host}:{port} is already in use by another process "
            "(advisory check; the service may still report a bind error in its log)",
        )

    log_path = logs_dir() / f"{name}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = svc.launch_env(port)
    env.setdefault("PYTHONUNBUFFERED", "1")

    # Ask the service to record its *real* server pid (venv python.exe on
    # Windows is a shim — the Popen pid and the serving pid differ).
    pid_file = server_pid_file(name, svc.cwd or str(config_dir))
    if SERVICES[name].pid_env:
        env[SERVICES[name].pid_env] = str(pid_file)
    pid_file.unlink(missing_ok=True)  # drop any stale pidfile first

    try:
        with open(log_path, "ab") as log_handle:
            proc = spawn_detached(svc.command, env=env, cwd=svc.cwd or str(config_dir), stdout_handle=log_handle)
    except OSError as exc:
        return StartResult(False, f"{name}: failed to launch {svc.command[0]!r}: {exc}")

    create_time = None
    server_pid = server_create_time = None
    for _ in range(20):
        if create_time is None:
            create_time = process_create_time(proc.pid)
        if server_pid is None:
            server_pid, server_create_time = _read_server_pid(pid_file)
        if (create_time is not None and server_pid is not None) or proc.poll() is not None:
            break
        time.sleep(0.05)

    state.records[name] = new_record(
        pid=proc.pid,
        create_time=create_time,
        host=svc.host,
        port=port,
        command=svc.command,
        cwd=svc.cwd or str(config_dir),
        log_file=str(log_path),
        server_pid=server_pid,
        server_create_time=server_create_time,
    )
    try:
        save_state(state)
    except RuntimeError as exc:
        proc.kill()
        proc.wait()
        state.records.pop(name, None)
        return StartResult(False, f"{name}: {exc} — launched process was terminated to avoid an orphan")

    def _died_during_startup() -> OpResult:
        state.records.pop(name, None)
        with contextlib.suppress(RuntimeError):
            save_state(state)
        tail = _tail(log_path)
        detail = f" — last log lines:\n{tail}" if tail else f" — see {log_path}"
        return OpResult(False, f"{name}: exited with code {proc.returncode} during startup{detail}")

    deadline = time.monotonic() + STARTUP_GRACE_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return _died_during_startup()
        time.sleep(0.1)

    # Bounded readiness wait: keep probing until the service verifies or
    # the timeout expires — we report exactly what was checked. The real
    # server pid is adopted as soon as its pidfile appears (services
    # write it when the app starts serving, which can lag the spawn).
    record = state.records[name]
    deadline = time.monotonic() + READINESS_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return _died_during_startup()
        if adopt_server_pid(name, record):
            with contextlib.suppress(RuntimeError):
                save_state(state)
        ready, method = check_readiness(svc.host, port, svc.ready_path)
        if ready:
            override_note = (
                " (saved port unchanged)" if port_override is not None and port_override != svc.port else ""
            )
            return OpResult(
                True,
                f"{name}: started pid {probe_target(record)[0]} on {svc.host}:{port}{override_note}; "
                f"ready ({method}); log: {log_path}",
            )
        time.sleep(0.2)

    override_note = " (saved port unchanged)" if port_override is not None and port_override != svc.port else ""
    return OpResult(
        True,
        f"{name}: started pid {probe_target(record)[0]} on {svc.host}:{port}{override_note}; "
        f"readiness unknown (nothing verified within {READINESS_TIMEOUT_SECONDS:.0f}s); log: {log_path}",
    )


def _wait_until_stopped(rec: RuntimeRecord, timeout: float) -> bool:
    """True once the *serving* process is gone. Identity (not bare pid
    existence) is checked so a reused pid is never counted as ours."""
    pid, create_time = probe_target(rec)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if probe_process(pid, create_time) != Probe.RUNNING:
            return True
        time.sleep(0.1)
    return probe_process(pid, create_time) != Probe.RUNNING


def _signal_graceful(rec: RuntimeRecord) -> None:
    if sys.platform == "win32":
        # No graceful console-signal path exists for DETACHED_PROCESS;
        # taskkill /T /F terminates the tree rooted at the real server pid.
        # The launcher shim is the server's parent, not child, so it needs
        # its own verified kill.
        target, _ = probe_target(rec)
        subprocess.run(["taskkill", "/PID", str(target), "/T", "/F"], capture_output=True)
        if rec.pid != target and probe_process(rec.pid, rec.create_time) == Probe.RUNNING:
            subprocess.run(["taskkill", "/PID", str(rec.pid), "/T", "/F"], capture_output=True)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(rec.pid, signal.SIGTERM)  # group: start_new_session made pid the leader


def _signal_kill(rec: RuntimeRecord) -> None:
    if sys.platform == "win32":
        return  # taskkill was already forced
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(rec.pid, signal.SIGKILL)


def _stop_record(name: str, state: State, rec: RuntimeRecord) -> OpResult:
    """Signal and reap one verified process. Caller holds the lock."""
    pid, create_time = probe_target(rec)
    if probe_process(pid, create_time) != Probe.RUNNING:
        state.records.pop(name, None)
        with contextlib.suppress(RuntimeError):
            save_state(state)
        return OpResult(True, f"{name}: already stopped")
    _signal_graceful(rec)
    if not _wait_until_stopped(rec, STOP_GRACE_SECONDS):
        _signal_kill(rec)
        if not _wait_until_stopped(rec, KILL_GRACE_SECONDS):
            return OpResult(
                False,
                f"{name}: process {pid} did not exit after termination was escalated; "
                "leaving the state record in place — investigate manually",
            )
    state.records.pop(name, None)
    save_state(state)
    return OpResult(True, f"{name}: stopped (was pid {pid})")


def stop_service(name: str) -> OpResult:
    """Stop one service. Caller holds the lock."""
    state = load_state(state_dir())
    probes = refresh(state)
    probe, rec = probes.get(name, (None, None))
    if probe is None or probe in (Probe.NOT_RUNNING, Probe.MISMATCH):
        return OpResult(True, f"{name}: not running")
    if probe == Probe.UNKNOWN:
        return OpResult(
            False,
            f"{name}: recorded pid {rec.pid} cannot be verified — refusing to signal it; "
            "identify the process manually and remove the stale record if it is not ours",
        )
    return _stop_record(name, state, rec)


def restart_service(name: str, svc: ServiceConfig, *, config_dir: Path) -> OpResult:
    """Restart one service using its saved configuration. Caller holds the lock."""
    state = load_state(state_dir())
    probes = refresh(state)
    probe, rec = probes.get(name, (None, None))
    was_running = probe == Probe.RUNNING
    if probe == Probe.UNKNOWN:
        return OpResult(
            False,
            f"{name}: recorded pid {rec.pid} cannot be verified — refusing to signal it; "
            "not starting a replacement either",
        )
    if was_running:
        stop_result = _stop_record(name, state, rec)
        if not stop_result.ok:
            return OpResult(False, f"{name}: stop failed ({stop_result.message}); not starting a replacement")
    start = start_service(name, svc, config_dir=config_dir)
    prefix = "" if was_running else f"{name}: was not running; "
    return OpResult(start.ok, prefix + start.message)
