"""Runtime state, process identity, and status behavior."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import combined_output, write_config
from opal_orchestrator.cli import app
from opal_orchestrator.paths import state_dir
from opal_orchestrator.process import Probe, probe_process, process_create_time
from opal_orchestrator.state import load_state, new_record, save_state


@pytest.fixture()
def sleeper(tmp_path):
    """A harmless real process; always cleaned up."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _record_service(tmp_path: Path, name: str, proc: subprocess.Popen) -> None:
    """Record proc as `name` the way `opal service start` would."""
    state = load_state(state_dir())
    state.records[name] = new_record(
        pid=proc.pid,
        create_time=process_create_time(proc.pid),
        host="127.0.0.1",
        port=8123,
        command=["python", "-m", "fake"],
        cwd=str(tmp_path),
        log_file=str(tmp_path / ".opal" / "logs" / f"{name}.log"),
    )
    save_state(state)


def _wait_dead(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    proc.wait(timeout=timeout)


def test_create_time_stable_for_live_process(sleeper):
    token = process_create_time(sleeper.pid)
    assert token is not None
    assert probe_process(sleeper.pid, token) == Probe.RUNNING


def test_dead_pid_reports_not_running(sleeper):
    token = process_create_time(sleeper.pid)
    sleeper.kill()
    _wait_dead(sleeper)
    # the OS may take a moment to release the pid
    deadline = time.monotonic() + 10
    result = probe_process(sleeper.pid, token)
    while result != Probe.NOT_RUNNING and time.monotonic() < deadline:
        time.sleep(0.1)
        result = probe_process(sleeper.pid, token)
    assert result == Probe.NOT_RUNNING


def test_pid_alive_with_wrong_identity_is_mismatch(sleeper):
    assert probe_process(sleeper.pid, 999999999999) == Probe.MISMATCH


def test_missing_identity_is_unknown_not_running(sleeper):
    assert probe_process(sleeper.pid, None) == Probe.UNKNOWN


def test_status_running_service(runner, tmp_path, sleeper):
    write_config(tmp_path)
    _record_service(tmp_path, "look", sleeper)
    result = runner.invoke(app, ["service", "status", "look"])
    assert result.exit_code == 0
    assert "running" in result.output and str(sleeper.pid) in result.output


def test_status_table_marks_stopped(runner, tmp_path):
    write_config(tmp_path)
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    assert "stopped" in result.output
    for name in ("look", "listen", "say", "think"):
        assert name in result.output


def test_status_prunes_stale_record(runner, tmp_path, sleeper):
    write_config(tmp_path)
    _record_service(tmp_path, "say", sleeper)
    sleeper.kill()
    _wait_dead(sleeper)
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    # stale record removed from state.json
    assert "say" not in load_state(state_dir()).records


def test_status_detects_pid_reuse_and_protects(runner, tmp_path, sleeper):
    """A record whose pid now belongs to a different process must not be trusted."""
    write_config(tmp_path)
    state = load_state(state_dir())
    state.records["think"] = new_record(
        pid=sleeper.pid,
        create_time=424242,  # not sleeper's real create_time
        host="127.0.0.1",
        port=8080,
        command=["python", "-m", "fake"],
        cwd=str(tmp_path),
        log_file="x",
    )
    save_state(state)
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    assert "pid reused" in combined_output(result)
    assert sleeper.poll() is None  # inspecting status never harms processes
    assert "think" not in load_state(state_dir()).records


def test_status_without_config_still_works(runner, tmp_path, sleeper):
    _record_service(tmp_path, "listen", sleeper)
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    assert "listen" in result.output and "running" in result.output


def test_corrupt_state_quarantined(runner, tmp_path):
    write_config(tmp_path)
    sdir = state_dir()
    sdir.mkdir(parents=True)
    (sdir / "state.json").write_text("{not json", encoding="utf-8")
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    assert "corrupt" in combined_output(result)
    assert (sdir / "state.json.corrupt").is_file()


def test_state_roundtrip(tmp_path):
    state = load_state(state_dir())
    state.records["look"] = new_record(
        pid=123,
        create_time=456,
        host="127.0.0.1",
        port=8002,
        command=["py", "-m", "x"],
        cwd="/tmp",
        log_file="/tmp/x.log",
    )
    save_state(state)
    loaded = load_state(state_dir())
    rec = loaded.records["look"]
    assert (rec.pid, rec.create_time, rec.port) == (123, 456, 8002)
    assert json.loads((state_dir() / "state.json").read_text())["version"] == 1


def test_sigterm_fixture_cleanup_works(sleeper):
    """Sanity: the fixture's own process is signalable, keeping tests honest."""
    if sys.platform == "win32":
        sleeper.terminate()
    else:
        sleeper.send_signal(signal.SIGTERM)
    _wait_dead(sleeper)
    assert sleeper.poll() is not None
