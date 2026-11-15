"""Configuration loading, validation, and update behavior."""

from __future__ import annotations

import yaml

from conftest import combined_output, fixture_command, write_config
from opal_orchestrator.cli import app


def test_list_without_config_fails(runner, tmp_path):
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    out = combined_output(result)
    assert "not found" in out and "opal.yaml" in out


def test_list_shows_all_services(runner, tmp_path):
    write_config(tmp_path)
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 0
    for name, port in (("look", "8002"), ("listen", "8000"), ("say", "8001"), ("think", "8080")):
        assert name in result.output and port in result.output


def test_list_marks_unconfigured_services(runner, tmp_path):
    write_config(tmp_path, services={"say": {"command": fixture_command(), "port": 9001}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 0
    assert "not configured" in result.output
    assert "9001" in result.output


def test_show_displays_saved_settings(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": fixture_command(), "port": 8012, "host": "0.0.0.0"}})
    result = runner.invoke(app, ["service", "show", "look"])
    assert result.exit_code == 0
    assert "8012" in result.output and "0.0.0.0" in result.output
    assert "OPAL_LOOK_PORT" in result.output


def test_show_unconfigured_service_fails(runner, tmp_path):
    write_config(tmp_path, services={"say": {"command": fixture_command()}})
    result = runner.invoke(app, ["service", "show", "look"])
    assert result.exit_code == 1
    assert "not configured" in combined_output(result)


def test_malformed_yaml_rejected(runner, tmp_path):
    (tmp_path / "opal.yaml").write_text("services: [oops\n  bad: {", encoding="utf-8")
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    assert "malformed YAML" in combined_output(result)


def test_empty_config_rejected(runner, tmp_path):
    (tmp_path / "opal.yaml").write_text("", encoding="utf-8")
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    assert "empty" in combined_output(result)


def test_unknown_service_rejected(runner, tmp_path):
    write_config(tmp_path, services={"bogus": {"command": fixture_command()}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    out = combined_output(result)
    assert "unknown service 'bogus'" in out and "look" in out


def test_missing_command_rejected(runner, tmp_path):
    write_config(tmp_path, services={"look": {"port": 8002}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    assert "command" in combined_output(result)


def test_command_must_be_string_list(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": "echo hi"}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1


def test_unknown_setting_key_rejected(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": fixture_command(), "bogus_key": 1}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    assert "unknown keys" in combined_output(result)


def test_nonexistent_cwd_rejected(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": fixture_command(), "cwd": str(tmp_path / "nope")}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1
    assert "cwd" in combined_output(result)


def test_invalid_ports_rejected_in_config(runner, tmp_path):
    for bad in (0, 70000, "abc", True, 8000.5, -1):
        write_config(tmp_path, services={"look": {"command": fixture_command(), "port": bad}})
        result = runner.invoke(app, ["service", "list"])
        assert result.exit_code == 1, f"port {bad!r} accepted"
        assert "port" in combined_output(result)


def test_string_digits_port_accepted(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": fixture_command(), "port": "8123"}})
    result = runner.invoke(app, ["service", "show", "look"])
    assert result.exit_code == 0 and "8123" in result.output


def test_env_values_coerced_and_nested_rejected(runner, tmp_path):
    write_config(tmp_path, services={"look": {"command": fixture_command(), "env": {"A": 1, "B": "x"}}})
    assert runner.invoke(app, ["service", "list"]).exit_code == 0
    write_config(tmp_path, services={"look": {"command": fixture_command(), "env": {"A": [1]}}})
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 1 and "env" in combined_output(result)


def test_update_port_roundtrip(runner, tmp_path):
    path = write_config(tmp_path)
    result = runner.invoke(app, ["service", "update", "look", "--port", "9100"])
    assert result.exit_code == 0
    assert "8002 -> 9100" in combined_output(result)
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["services"]["look"]["port"] == 9100
    # other services untouched
    assert saved["services"]["think"]["port"] == 8080 if "port" in saved["services"]["think"] else True


def test_update_preserves_unrelated_config(runner, tmp_path):
    path = write_config(
        tmp_path,
        services={
            "look": {"command": fixture_command(), "env": {"KEEP": "yes"}},
            "say": {"command": fixture_command(), "port": 8123},
        },
        extra={"unrelated_top_level": {"nested": [1, 2, 3]}},
    )
    result = runner.invoke(app, ["service", "update", "look", "--port", "9200"])
    assert result.exit_code == 0
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["unrelated_top_level"] == {"nested": [1, 2, 3]}
    assert saved["services"]["look"]["env"] == {"KEEP": "yes"}
    assert saved["services"]["say"]["port"] == 8123


def test_update_same_port_is_noop(runner, tmp_path):
    write_config(tmp_path)
    result = runner.invoke(app, ["service", "update", "say", "--port", "8001"])
    assert result.exit_code == 0
    assert "unchanged" in combined_output(result)


def test_update_unconfigured_service_fails(runner, tmp_path):
    write_config(tmp_path, services={"say": {"command": fixture_command()}})
    result = runner.invoke(app, ["service", "update", "look", "--port", "9000"])
    assert result.exit_code == 1
    assert "not configured" in combined_output(result)


def test_update_without_config_fails(runner, tmp_path):
    result = runner.invoke(app, ["service", "update", "look", "--port", "9000"])
    assert result.exit_code == 1


def test_opal_config_env_override(runner, tmp_path, monkeypatch):
    cfg_dir = tmp_path / "elsewhere"
    cfg_dir.mkdir()
    write_config(cfg_dir, services={"think": {"command": fixture_command(), "port": 8888}})
    monkeypatch.setenv("OPAL_CONFIG", str(cfg_dir / "opal.yaml"))
    result = runner.invoke(app, ["service", "show", "think"])
    assert result.exit_code == 0 and "8888" in result.output


def test_update_result_is_loadable(runner, tmp_path):
    write_config(tmp_path)
    runner.invoke(app, ["service", "update", "think", "--port", "9999"])
    result = runner.invoke(app, ["service", "list"])
    assert result.exit_code == 0 and "9999" in result.output
