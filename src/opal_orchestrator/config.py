"""Validated persistent configuration loaded from opal.yaml.

Schema (all under a top-level ``services:`` mapping; unknown top-level keys
are ignored but preserved on write):

    services:
      look:
        command: ["C:/gh/opal/opal-look/.venv/Scripts/python.exe", "-m", "opal_look"]
        cwd: "C:/gh/opal/opal-look"       # optional; defaults to the opal cwd
        host: "127.0.0.1"                  # optional
        port: 8002                         # optional; per-service default
        env: {EXTRA_VAR: "value"}          # optional extra env vars

Host/port are never put in ``command``; the orchestrator injects them via
each service's own env vars (see services.py).
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from opal_orchestrator.services import SERVICES

DEFAULT_HOST = "127.0.0.1"
_ALLOWED_SERVICE_KEYS = {"command", "cwd", "host", "port", "env", "ready_path"}


class ConfigError(Exception):
    """Raised for missing, malformed, or invalid configuration."""


@dataclass
class ServiceConfig:
    name: str
    command: list[str]
    cwd: str | None = None
    host: str = DEFAULT_HOST
    port: int = 0
    env: dict[str, str] = field(default_factory=dict)
    ready_path: str | None = None  # optional HTTP path probed for readiness (expects 200)

    def launch_env(self, port: int | None = None) -> dict[str, str]:
        """Child-process environment: user env vars plus injected host/port."""
        from opal_orchestrator.services import SERVICES as _S

        env = dict(os.environ)
        env.update(self.env)
        spec = _S[self.name]
        env[spec.env_prefix + "HOST"] = self.host
        env[spec.env_prefix + "PORT"] = str(port if port is not None else self.port)
        return env


@dataclass
class Config:
    path: Path
    services: dict[str, ServiceConfig]
    raw: dict[str, Any]


def _fail(path: Path, msg: str) -> None:
    raise ConfigError(f"{path}: {msg}")


def _validate_service(path: Path, name: str, entry: Any) -> ServiceConfig:
    ctx = f"service '{name}'"
    if not isinstance(entry, dict):
        _fail(path, f"{ctx} must be a mapping of settings")
    unknown = sorted(set(entry) - _ALLOWED_SERVICE_KEYS)
    if unknown:
        _fail(path, f"{ctx} has unknown keys {unknown}; allowed: {sorted(_ALLOWED_SERVICE_KEYS)}")

    command = entry.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(a, str) and a for a in command):
        _fail(path, f"{ctx}.command must be a non-empty list of argument strings")

    cwd = entry.get("cwd")
    if cwd is not None:
        if not isinstance(cwd, str) or not cwd:
            _fail(path, f"{ctx}.cwd must be a non-empty path string")
        elif not Path(cwd).expanduser().is_dir():
            _fail(path, f"{ctx}.cwd does not exist or is not a directory: {cwd}")

    host = entry.get("host", DEFAULT_HOST)
    if not isinstance(host, str) or not host.strip():
        _fail(path, f"{ctx}.host must be a non-empty string")

    port = entry.get("port", SERVICES[name].default_port)
    if isinstance(port, (bool, float)):
        _fail(path, f"{ctx}.port must be an integer between 1 and 65535")
    if isinstance(port, str):
        if port.isdigit():
            port = int(port)
        else:
            _fail(path, f"{ctx}.port must be an integer between 1 and 65535")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        _fail(path, f"{ctx}.port must be an integer between 1 and 65535")

    env_raw = entry.get("env", {})
    if not isinstance(env_raw, dict):
        _fail(path, f"{ctx}.env must be a mapping of variable names to values")
    env: dict[str, str] = {}
    for key, value in env_raw.items():
        if not isinstance(key, str) or not key:
            _fail(path, f"{ctx}.env keys must be non-empty strings")
        if isinstance(value, (dict, list)) or value is None:
            _fail(path, f"{ctx}.env['{key}'] must be a scalar value")
        env[key] = value if isinstance(value, str) else str(value)

    ready_path = entry.get("ready_path")
    if ready_path is not None and (not isinstance(ready_path, str) or not ready_path.startswith("/")):
        _fail(path, f"{ctx}.ready_path must be a URL path starting with '/'")

    return ServiceConfig(
        name=name, command=list(command), cwd=cwd, host=host.strip(), port=port, env=env, ready_path=ready_path
    )


def parse_config(raw: Any, path: Path) -> dict[str, ServiceConfig]:
    if raw is None:
        _fail(path, "config file is empty; add a 'services:' mapping (see opal.yaml.example)")
    if not isinstance(raw, dict):
        _fail(path, "top level must be a mapping with a 'services:' section")
    services_raw = raw.get("services", {})
    if not isinstance(services_raw, dict):
        _fail(path, "'services' must be a mapping of service name to settings")
    services: dict[str, ServiceConfig] = {}
    for name, entry in services_raw.items():
        if name not in SERVICES:
            _fail(path, f"unknown service '{name}'; expected one of: {', '.join(SERVICES)}")
        services[name] = _validate_service(path, name, entry)
    return services


def load_config(path: Path) -> Config:
    if not path.is_file():
        raise ConfigError(
            f"config file not found: {path} — create opal.yaml in this directory "
            "(see opal.yaml.example) or point OPAL_CONFIG at one"
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise ConfigError(f"{path}: malformed YAML{where}: {getattr(exc, 'problem', exc)}") from exc
    return Config(path=path, services=parse_config(raw, path), raw=raw if isinstance(raw, dict) else {})


def save_config(config: Config) -> None:
    """Atomically write config.raw back to config.path (temp file + os.replace)."""
    text = yaml.safe_dump(config.raw, sort_keys=False, default_flow_style=False)
    path = config.path
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
        ) as tmp:
            tmp_name = tmp.name
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)
        raise ConfigError(f"failed to write {path}: {exc}") from exc


def update_port(config: Config, name: str, port: int) -> None:
    """Set the saved port for one service, preserving all other configuration."""
    config.services[name].port = port
    config.raw.setdefault("services", {}).setdefault(name, {})["port"] = port
    save_config(config)
