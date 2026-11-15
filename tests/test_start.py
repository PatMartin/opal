"""Background start behavior with real detached fixture processes."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from conftest import combined_output, write_config
from opal_orchestrator.cli import app
from opal_orchestrator.paths import state_dir
from opal_orchestrator.state import load_state

FIXTURE = str(Path(__file__).parent / "fixtures" / "toy_service.py")


def toy_command() -> list[str]:
    return [sys.executable, FIXTURE]


def _kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        import contextlib
        import signal

        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)


@pytest.fixture(autouse=True)
def cleanup_fixtures(tmp_path):
    """Kill every recorded fixture process after each test."""
    yield
    state = load_state(state_dir())
    for rec in state.records.values():
        _kill_pid(rec.pid)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _record(name: str):
    return load_state(state_dir()).records.get(name)


def test_start_launches_detached_service(runner, tmp_path):
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 0, combined_output(result)
    assert "started" in combined_output(result)
    rec = _record("look")
    assert rec is not None and rec.port == port
    status = runner.invoke(app, ["service", "status", "look"])
    assert "running" in status.output and str(rec.pid) in status.output
    # log captured stdout
    log = Path(rec.log_file).read_text(encoding="utf-8")
    assert "toy-service" in log


def test_second_start_is_noop(runner, tmp_path):
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    assert runner.invoke(app, ["service", "start", "look"]).exit_code == 0
    first = _record("look")
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 0 and "already running" in combined_output(result)
    assert _record("look").pid == first.pid


def test_start_port_override_requires_restart_when_running(runner, tmp_path):
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    assert runner.invoke(app, ["service", "start", "look"]).exit_code == 0
    result = runner.invoke(app, ["service", "start", "look", "--port", str(_free_port())])
    assert result.exit_code == 1
    assert "already running" in combined_output(result)


def test_start_port_override_applies_to_launch_only(runner, tmp_path):
    saved, override = _free_port(), _free_port()
    cfg_path = write_config(tmp_path, services={"look": {"command": toy_command(), "port": saved}})
    result = runner.invoke(app, ["service", "start", "look", "--port", str(override)])
    assert result.exit_code == 0, combined_output(result)
    rec = _record("look")
    assert rec.port == override
    saved_doc = yaml.safe_load(cfg_path.read_text())
    assert saved_doc["services"]["look"]["port"] == saved


def test_port_conflict_reported(runner, tmp_path):
    port = _free_port()
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", port))
    blocker.listen()
    try:
        write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
        result = runner.invoke(app, ["service", "start", "look"])
        assert result.exit_code == 1
        assert "already in use" in combined_output(result)
        assert _record("look") is None
    finally:
        blocker.close()


def test_start_unconfigured_service_fails(runner, tmp_path):
    write_config(tmp_path, services={"say": {"command": toy_command()}})
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 1 and "not configured" in combined_output(result)


def test_missing_executable_fails(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": [str(tmp_path / "no-such-exe"), "x"], "port": _free_port()}})
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 1
    assert "failed to launch" in combined_output(result)
    assert _record("look") is None


def test_early_exit_reported_with_log(runner, tmp_path):
    write_config(
        tmp_path,
        services={"look": {"command": [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"], "port": _free_port()}},
    )
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 1
    out = combined_output(result)
    assert "exited with code 3" in out and "boom" in out
    assert _record("look") is None


def test_server_pidfile_tracked_for_pid_env_services(runner, tmp_path):
    """Services honoring *_PID_FILE get their real server pid recorded."""
    port = _free_port()
    write_config(tmp_path, services={"listen": {"command": toy_command(), "port": port}})
    result = runner.invoke(app, ["service", "start", "listen"])
    assert result.exit_code == 0, combined_output(result)
    # status triggers lazy pidfile adoption if startup's 1s poll missed it
    assert runner.invoke(app, ["service", "status", "listen"]).exit_code == 0
    rec = _record("listen")
    assert rec.server_pid is not None
    assert rec.server_create_time is not None
    from opal_orchestrator.process import Probe, probe_process

    assert probe_process(rec.server_pid, rec.server_create_time) == Probe.RUNNING


def test_service_survives_cli_exit(tmp_path):
    """Start via a real subprocess; the fixture must outlive the CLI."""
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    proc = subprocess.run(
        [sys.executable, "-m", "opal_orchestrator", "service", "start", "look"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    rec = _record("look")
    assert rec is not None
    time.sleep(0.3)
    from opal_orchestrator.process import Probe, probe_process

    assert probe_process(rec.pid, rec.create_time) == Probe.RUNNING


def test_concurrent_starts_do_not_duplicate(tmp_path):
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    procs = [
        subprocess.Popen(
            [sys.executable, "-m", "opal_orchestrator", "service", "start", "look"],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for _ in range(3)
    ]
    outputs = [p.communicate(timeout=60)[0] for p in procs]
    assert all(p.returncode == 0 for p in procs), outputs
    assert sum("started pid" in o for o in outputs) == 1
    rec = _record("look")
    assert rec is not None
