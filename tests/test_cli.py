"""CLI skeleton tests: signatures, validation, and explicit unimplemented failures."""

from __future__ import annotations

import contextlib

import pytest
from typer.testing import CliRunner

from opal_orchestrator.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """Isolate every test from the developer's real config/state paths."""
    monkeypatch.delenv("OPAL_CONFIG", raising=False)
    monkeypatch.delenv("OPAL_STATE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)


def _output(result) -> str:
    out = result.output or ""
    with contextlib.suppress(Exception):
        out += result.stderr or ""
    return out


def test_root_help_lists_service_group():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "service" in result.output


def test_service_help_lists_all_commands():
    result = runner.invoke(app, ["service", "--help"])
    assert result.exit_code == 0
    for name in ("list", "show", "update", "start", "stop", "restart", "status", "logs"):
        assert name in result.output


@pytest.mark.parametrize(
    "argv",
    [
        ["service", "list", "--help"],
        ["service", "show", "--help"],
        ["service", "update", "--help"],
        ["service", "start", "--help"],
        ["service", "stop", "--help"],
        ["service", "restart", "--help"],
        ["service", "status", "--help"],
        ["service", "logs", "--help"],
    ],
)
def test_each_command_help_works(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["service", "list"],
        ["service", "show", "look"],
        ["service", "update", "look", "--port", "9000"],
        ["service", "start", "look"],
        ["service", "start", "--all"],
        ["service", "stop", "look"],
        ["service", "stop", "--all"],
        ["service", "restart", "look"],
        ["service", "status"],
        ["service", "status", "look"],
        ["service", "logs", "look"],
        ["service", "logs", "look", "--follow"],
    ],
)
def test_unimplemented_commands_fail_explicitly(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code != 0
    assert "not implemented" in _output(result)


@pytest.mark.parametrize("argv", [["service", "start"], ["service", "stop"]])
def test_start_stop_require_service_or_all(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "argv",
    [["service", "start", "look", "--all"], ["service", "stop", "say", "--all"]],
)
def test_service_and_all_are_mutually_exclusive(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "argv",
    [
        ["service", "show", "bogus"],
        ["service", "start", "bogus"],
        ["service", "restart", "bogus"],
        ["service", "logs", "bogus"],
        ["service", "status", "bogus"],
    ],
)
def test_unknown_service_rejected(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code != 0


def test_update_requires_port():
    result = runner.invoke(app, ["service", "update", "look"])
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "argv",
    [
        ["service", "update", "look", "--port", "0"],
        ["service", "update", "look", "--port", "70000"],
        ["service", "update", "look", "--port", "abc"],
        ["service", "start", "look", "--port", "99999"],
        ["service", "start", "look", "--port", "-1"],
    ],
)
def test_invalid_ports_rejected(argv):
    result = runner.invoke(app, argv)
    assert result.exit_code != 0


def test_help_writes_no_config_or_state(tmp_path):
    result = runner.invoke(app, ["service", "--help"])
    assert result.exit_code == 0
    assert list(tmp_path.iterdir()) == []
