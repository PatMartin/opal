"""Bulk operations (--all) and readiness reporting."""

from __future__ import annotations

import socket
import time

import pytest
from test_start import _free_port, _kill_pid, _record, toy_command

from conftest import combined_output, write_config
from opal_orchestrator.cli import app
from opal_orchestrator.paths import state_dir
from opal_orchestrator.state import load_state


@pytest.fixture(autouse=True)
def cleanup_fixtures(tmp_path):
    yield
    for rec in load_state(state_dir()).records.values():
        _kill_pid(rec.pid)


def _four(tmp_path):
    ports = {}
    write_config(
        tmp_path,
        services={
            name: {"command": toy_command(), "port": (ports.setdefault(name, _free_port()))}
            for name in ("look", "listen", "say", "think")
        },
    )
    return ports


def test_start_all_starts_everything(runner, tmp_path):
    _four(tmp_path)
    result = runner.invoke(app, ["service", "start", "--all"])
    assert result.exit_code == 0, combined_output(result)
    out = combined_output(result)
    for name in ("look", "listen", "say", "think"):
        assert f"{name}: started" in out
        assert _record(name) is not None


def test_start_all_skips_unconfigured(runner, tmp_path):
    write_config(
        tmp_path,
        services={
            "look": {"command": toy_command(), "port": _free_port()},
            "say": {"command": toy_command(), "port": _free_port()},
        },
    )
    result = runner.invoke(app, ["service", "start", "--all"])
    assert result.exit_code == 0
    out = combined_output(result)
    assert "look: started" in out and "say: started" in out
    assert "listen: not configured (skipped)" in out
    assert "think: not configured (skipped)" in out


def test_start_all_partial_failure_exits_nonzero(runner, tmp_path):
    ports = _four(tmp_path)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", ports["listen"]))
    blocker.listen()
    try:
        result = runner.invoke(app, ["service", "start", "--all"])
        assert result.exit_code == 1
        out = combined_output(result)
        assert "look: started" in out  # successes still reported
        assert "listen: " in out and "already in use" in out
        assert _record("look") is not None and _record("listen") is None
    finally:
        blocker.close()


def test_start_all_with_port_rejected(runner, tmp_path):
    write_config(tmp_path)
    result = runner.invoke(app, ["service", "start", "--all", "--port", "9000"])
    assert result.exit_code != 0
    assert "--all" in combined_output(result)


def test_stop_all_stops_everything(runner, tmp_path):
    _four(tmp_path)
    assert runner.invoke(app, ["service", "start", "--all"]).exit_code == 0
    result = runner.invoke(app, ["service", "stop", "--all"])
    assert result.exit_code == 0
    out = combined_output(result)
    for name in ("look", "listen", "say", "think"):
        assert f"{name}: stopped" in out
        assert _record(name) is None


def test_stop_all_when_nothing_running(runner, tmp_path):
    write_config(tmp_path)
    result = runner.invoke(app, ["service", "stop", "--all"])
    assert result.exit_code == 0
    assert "not running" in combined_output(result)


def test_readiness_reported_after_start(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": _free_port()}})
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 0
    assert "ready (tcp accept)" in combined_output(result)


def test_status_shows_ready_column(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": _free_port()}})
    runner.invoke(app, ["service", "start", "look"])
    result = runner.invoke(app, ["service", "status"])
    assert result.exit_code == 0
    assert "READY" in result.output
    # toy service accepts TCP -> ready yes for look
    line = next(row for row in result.output.splitlines() if row.startswith("look"))
    assert "yes" in line


def test_http_ready_path_probe(runner, tmp_path):
    write_config(
        tmp_path,
        services={
            "look": {
                "command": toy_command(),
                "port": _free_port(),
                "ready_path": "/api/v1/health/ready",
                "env": {"TOY_HTTP": "1"},
            }
        },
    )
    result = runner.invoke(app, ["service", "start", "look"])
    assert result.exit_code == 0
    assert "ready (http GET /api/v1/health/ready)" in combined_output(result)


def test_readiness_unknown_when_never_listens(runner, tmp_path):
    """A service that stays alive but never binds reports unknown readiness."""
    import sys

    write_config(
        tmp_path,
        services={
            "look": {
                "command": [sys.executable, "-c", "import time; time.sleep(600)"],
                "port": _free_port(),
            }
        },
    )
    started = time.monotonic()
    result = runner.invoke(app, ["service", "start", "look"])
    elapsed = time.monotonic() - started
    assert result.exit_code == 0
    assert "readiness unknown" in combined_output(result)
    assert elapsed >= 9.5  # bounded wait actually ran
    # process is still running and tracked, just unverified-ready
    assert _record("look") is not None


def test_list_shows_runtime_state(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": toy_command(), "port": _free_port()}})
    runner.invoke(app, ["service", "start", "look"])
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 0
    assert "running" in result.output and "READY" in result.output
