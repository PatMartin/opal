"""Safe stop and restart behavior."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_start import _free_port, _kill_pid, _record, toy_command

from conftest import combined_output, write_config
from opal_orchestrator.cli import app
from opal_orchestrator.paths import state_dir
from opal_orchestrator.process import Probe, probe_process
from opal_orchestrator.state import load_state, new_record, save_state


@pytest.fixture(autouse=True)
def cleanup_fixtures(tmp_path):
    yield
    for rec in load_state(state_dir()).records.values():
        _kill_pid(rec.pid)


def _start(runner, tmp_path, name="look", port=None, env=None):
    port = port or _free_port()
    svc = {"command": toy_command(), "port": port}
    if env:
        svc["env"] = env
    write_config(tmp_path, services={name: svc})
    result = runner.invoke(app, ["service", "start", name])
    assert result.exit_code == 0, combined_output(result)
    return port


def test_stop_running_service(runner, tmp_path):
    _start(runner, tmp_path)
    rec = _record("look")
    result = runner.invoke(app, ["service", "stop", "look"])
    assert result.exit_code == 0 and "stopped" in combined_output(result)
    assert _record("look") is None
    assert probe_process(rec.pid, rec.create_time) != Probe.RUNNING


def test_stop_not_running_is_noop(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command()}})
    result = runner.invoke(app, ["service", "stop", "look"])
    assert result.exit_code == 0 and "not running" in combined_output(result)


def test_stop_twice_is_safe(runner, tmp_path):
    _start(runner, tmp_path)
    assert runner.invoke(app, ["service", "stop", "look"]).exit_code == 0
    result = runner.invoke(app, ["service", "stop", "look"])
    assert result.exit_code == 0 and "not running" in combined_output(result)


def test_stop_refuses_unverifiable_process(runner, tmp_path):
    """A recorded pid without identity must never be signaled."""
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        write_config(tmp_path, services={"look": {"command": toy_command()}})
        state = load_state(state_dir())
        state.records["look"] = new_record(
            pid=sleeper.pid, create_time=None, host="x", port=1, command=[], cwd=None, log_file="x"
        )
        save_state(state)
        result = runner.invoke(app, ["service", "stop", "look"])
        assert result.exit_code == 1
        assert "cannot be verified" in combined_output(result)
        assert sleeper.poll() is None  # protected
    finally:
        sleeper.kill()
        sleeper.wait()


def test_stop_never_kills_pid_reuse_victim(runner, tmp_path):
    """Record claims ownership of a live pid that is NOT ours — must not die."""
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        write_config(tmp_path, services={"look": {"command": toy_command()}})
        state = load_state(state_dir())
        state.records["look"] = new_record(
            pid=sleeper.pid, create_time=111, host="x", port=1, command=[], cwd=None, log_file="x"
        )
        save_state(state)
        result = runner.invoke(app, ["service", "stop", "look"])
        assert result.exit_code == 0 and "not running" in combined_output(result)
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


def test_restart_restarts_with_new_pid(runner, tmp_path):
    _start(runner, tmp_path)
    old = _record("look")
    result = runner.invoke(app, ["service", "restart", "look"])
    assert result.exit_code == 0, combined_output(result)
    new = _record("look")
    assert new is not None and new.pid != old.pid
    assert probe_process(old.pid, old.create_time) != Probe.RUNNING


def test_restart_applies_saved_port(runner, tmp_path):
    saved = _start(runner, tmp_path)
    new_port = _free_port()
    assert runner.invoke(app, ["service", "update", "look", "--port", str(new_port)]).exit_code == 0
    result = runner.invoke(app, ["service", "restart", "look"])
    assert result.exit_code == 0, combined_output(result)
    assert _record("look").port == new_port and new_port != saved


def test_restart_when_not_running_starts(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": _free_port()}})
    result = runner.invoke(app, ["service", "restart", "look"])
    assert result.exit_code == 0
    assert "was not running" in combined_output(result)
    assert _record("look") is not None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows termination is immediate, no grace period")
def test_sigterm_escalates_to_sigkill(runner, tmp_path):
    """A SIGTERM-ignoring service is still stopped via SIGKILL escalation."""
    _start(runner, tmp_path, env={"TOY_IGNORE_SIGTERM": "1"})
    rec = _record("look")
    started = time.monotonic()
    result = runner.invoke(app, ["service", "stop", "look"])
    elapsed = time.monotonic() - started
    assert result.exit_code == 0, combined_output(result)
    assert elapsed >= 9.0  # waited out the grace period
    assert probe_process(rec.pid, rec.create_time) != Probe.RUNNING


def test_stop_kills_child_processes(runner, tmp_path):
    _start(runner, tmp_path, env={"TOY_SPAWN_CHILD": "1"})
    rec = _record("look")
    log = Path(rec.log_file).read_text(encoding="utf-8")
    match = re.search(r"child pid=(\d+)", log)
    assert match, f"child pid not logged: {log}"
    child_pid = int(match.group(1))
    result = runner.invoke(app, ["service", "stop", "look"])
    assert result.exit_code == 0, combined_output(result)
    time.sleep(0.5)
    # child must be gone too: probe via liveness
    from opal_orchestrator.process import pid_exists

    assert not pid_exists(child_pid)


def test_restart_does_not_start_after_failed_stop(runner, tmp_path):
    """Craft an unverifiable record; restart must refuse to replace it."""
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        write_config(tmp_path, services={"look": {"command": toy_command(), "port": _free_port()}})
        state = load_state(state_dir())
        state.records["look"] = new_record(
            pid=sleeper.pid, create_time=None, host="x", port=1, command=[], cwd=None, log_file="x"
        )
        save_state(state)
        result = runner.invoke(app, ["service", "restart", "look"])
        assert result.exit_code == 1
        assert "cannot be verified" in combined_output(result)
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()
