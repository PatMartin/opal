"""Shared fixtures: isolated config/state dirs and a valid opal.yaml."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner


@pytest.fixture()
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Run every test in a fresh dir with no real opal.yaml/.opal leakage."""
    monkeypatch.delenv("OPAL_CONFIG", raising=False)
    monkeypatch.delenv("OPAL_STATE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def fixture_command() -> list[str]:
    return [sys.executable, "-c", "import time; time.sleep(600)"]


def write_config(tmp_path: Path, services: dict | None = None, extra: dict | None = None) -> Path:
    """Write an opal.yaml with valid minimal service entries plus extras."""
    if services is None:
        services = {name: {"command": fixture_command()} for name in ("look", "listen", "say", "think")}
    doc: dict = {"services": services}
    if extra:
        doc.update(extra)
    path = tmp_path / "opal.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def combined_output(result) -> str:
    import contextlib

    out = result.output or ""
    with contextlib.suppress(Exception):
        out += result.stderr or ""
    return out
