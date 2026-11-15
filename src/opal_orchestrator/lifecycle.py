"""Service lifecycle: start, and (later) stop/restart shared helpers."""

from __future__ import annotations

import contextlib
import socket
import time
from dataclasses import dataclass
from pathlib import Path

from opal_orchestrator.config import ServiceConfig
from opal_orchestrator.paths import logs_dir, state_dir
from opal_orchestrator.process import Probe, process_create_time, spawn_detached
from opal_orchestrator.runtime import refresh
from opal_orchestrator.state import load_state, new_record, save_state

# Bounded window during which an immediate crash is still attributed to
# the launch itself. Longer-term health is probed separately (readiness).
STARTUP_GRACE_SECONDS = 2.0


@dataclass
class StartResult:
    ok: bool
    message: str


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

    try:
        with open(log_path, "ab") as log_handle:
            proc = spawn_detached(svc.command, env=env, cwd=svc.cwd or str(config_dir), stdout_handle=log_handle)
    except OSError as exc:
        return StartResult(False, f"{name}: failed to launch {svc.command[0]!r}: {exc}")

    create_time = None
    for _ in range(20):
        create_time = process_create_time(proc.pid)
        if create_time is not None or proc.poll() is not None:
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
    )
    try:
        save_state(state)
    except RuntimeError as exc:
        proc.kill()
        proc.wait()
        state.records.pop(name, None)
        return StartResult(False, f"{name}: {exc} — launched process was terminated to avoid an orphan")

    deadline = time.monotonic() + STARTUP_GRACE_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            state.records.pop(name, None)
            with contextlib.suppress(RuntimeError):
                save_state(state)
            tail = _tail(log_path)
            detail = f" — last log lines:\n{tail}" if tail else f" — see {log_path}"
            return StartResult(False, f"{name}: exited with code {proc.returncode} during startup{detail}")
        time.sleep(0.1)

    override_note = " (saved port unchanged)" if port_override is not None and port_override != svc.port else ""
    return StartResult(True, f"{name}: started pid {proc.pid} on {svc.host}:{port}{override_note}; log: {log_path}")
