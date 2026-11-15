"""Log viewing and follow behavior."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest
from test_start import _free_port, _record, toy_command

from conftest import combined_output, write_config
from opal_orchestrator.cli import app
from opal_orchestrator.paths import logs_dir, state_dir
from opal_orchestrator.state import load_state


@pytest.fixture(autouse=True)
def cleanup_fixtures(tmp_path):
    yield
    for rec in load_state(state_dir()).records.values():
        from test_start import _kill_pid

        _kill_pid(rec.pid)


def _running_service(runner, tmp_path):
    port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": port}})
    assert runner.invoke(app, ["service", "start", "look"]).exit_code == 0
    return _record("look")


def test_logs_without_file_fails(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command()}})
    result = runner.invoke(app, ["service", "logs", "look"])
    assert result.exit_code == 1
    assert "no log file" in combined_output(result)


def test_logs_shows_captured_output(runner, tmp_path):
    _running_service(runner, tmp_path)
    result = runner.invoke(app, ["service", "logs", "look"])
    assert result.exit_code == 0
    assert "toy-service" in result.output


def test_logs_tail_is_bounded(runner, tmp_path):
    logs_dir().mkdir(parents=True, exist_ok=True)
    (logs_dir() / "look.log").write_text("\n".join(f"line-{i:03d}" for i in range(300)) + "\n")
    result = runner.invoke(app, ["service", "logs", "look"])
    assert result.exit_code == 0
    assert "line-299" in result.output
    assert "line-050" not in result.output  # older than the 200-line window


def test_logs_works_for_stopped_service(runner, tmp_path):
    logs_dir().mkdir(parents=True, exist_ok=True)
    (logs_dir() / "say.log").write_text("old output\n")
    result = runner.invoke(app, ["service", "logs", "say"])
    assert result.exit_code == 0 and "old output" in result.output


def test_follow_streams_and_viewer_death_leaves_service(tmp_path):
    rec_port = _free_port()
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": rec_port}})
    starter = subprocess.run(
        [sys.executable, "-m", "opal_orchestrator", "service", "start", "look"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert starter.returncode == 0, starter.stderr

    follower = subprocess.Popen(
        [sys.executable, "-u", "-m", "opal_orchestrator", "service", "logs", "look", "--follow"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        time.sleep(1.0)
        log = logs_dir() / "look.log"
        marker = f"marker-{int(time.time())}"
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(marker + "\n")
        time.sleep(1.5)
    finally:
        follower.terminate()
        out, _ = follower.communicate(timeout=10)
    assert "toy-service" in out
    assert marker in out  # appended after follow started — streamed live

    # the managed service must still be running and tracked
    rec = _record("look")
    assert rec is not None
    from opal_orchestrator.process import Probe, probe_process

    assert probe_process(rec.pid, rec.create_time) == Probe.RUNNING
