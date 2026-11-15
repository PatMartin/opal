"""opal — local orchestrator for the OPAL suite services (look, listen, say, think)."""

from __future__ import annotations

import contextlib
from enum import StrEnum
from pathlib import Path

import typer

from opal_orchestrator.config import Config, ConfigError, ServiceConfig, load_config, update_port
from opal_orchestrator.lifecycle import restart_service, start_service, stop_service
from opal_orchestrator.locks import LockTimeout, file_lock
from opal_orchestrator.logs import follow as follow_log
from opal_orchestrator.logs import log_path_for, tail_lines
from opal_orchestrator.paths import config_path, lock_path, logs_dir, state_dir
from opal_orchestrator.process import Probe
from opal_orchestrator.runtime import refresh
from opal_orchestrator.services import SERVICES
from opal_orchestrator.state import RuntimeRecord, State, load_state


class ServiceName(StrEnum):
    """Managed OPAL services."""

    look = "look"
    listen = "listen"
    say = "say"
    think = "think"


app = typer.Typer(
    name="opal",
    help="Local orchestrator for the OPAL suite services (look, listen, say, think).",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
service_app = typer.Typer(
    help="Start, stop, and inspect managed OPAL services.",
    no_args_is_help=True,
)
app.add_typer(service_app, name="service")


def _fail(msg: str) -> None:
    typer.echo(f"error: {msg}", err=True)
    raise typer.Exit(code=1)


def _unimplemented(command: str) -> None:
    typer.echo(f"opal service {command}: not implemented yet", err=True)
    raise typer.Exit(code=1)


def _load_or_exit() -> Config:
    try:
        return load_config(config_path())
    except ConfigError as exc:
        _fail(str(exc))


def _require_configured(config: Config, name: str) -> ServiceConfig:
    svc = config.services.get(name)
    if svc is None:
        _fail(f"service '{name}' is not configured in {config.path}")
    return svc


def _select_target(service: ServiceName | None, all_services: bool) -> None:
    """Enforce 'exactly one of SERVICE or --all' for start/stop."""
    if service is None and not all_services:
        raise typer.BadParameter("provide a SERVICE name or --all")
    if service is not None and all_services:
        raise typer.BadParameter("SERVICE and --all are mutually exclusive")


def _table(rows: list[list[str]], headers: list[str]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True))]
    lines += ["  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in rows]
    return "\n".join(lines)


@service_app.command("list")
def list_cmd() -> None:
    """List managed services with saved and active settings."""
    config = _load_or_exit()
    rows = []
    for name in SERVICES:
        svc = config.services.get(name)
        if svc is None:
            rows.append([name, "-", "-", "-", "not configured"])
        else:
            command = " ".join(svc.command)
            rows.append([name, svc.host, str(svc.port), svc.cwd or "-", command])
    typer.echo(_table(rows, ["SERVICE", "HOST", "PORT", "CWD", "COMMAND"]))


@service_app.command("show")
def show(service: ServiceName) -> None:
    """Show saved configuration and runtime state for one service."""
    config = _load_or_exit()
    svc = _require_configured(config, service.value)
    typer.echo(f"service: {svc.name}")
    typer.echo(f"host: {svc.host}")
    typer.echo(f"port: {svc.port} (saved)")
    typer.echo(f"cwd: {svc.cwd or Path.cwd()}")
    typer.echo(f"command: {' '.join(svc.command)}")
    if svc.env:
        typer.echo("env:")
        for key, value in sorted(svc.env.items()):
            typer.echo(f"  {key}={value}")
    spec = SERVICES[svc.name]
    typer.echo(f"injected at launch: {spec.env_prefix}HOST={svc.host} {spec.env_prefix}PORT={svc.port}")


@service_app.command("update")
def update(
    service: ServiceName,
    port: int = typer.Option(..., "--port", min=1, max=65535, help="New saved port (applies on next start/restart)."),
) -> None:
    """Update a service's saved configuration."""
    try:
        with file_lock(lock_path()):
            config = _load_or_exit()
            svc = _require_configured(config, service.value)
            if svc.port == port:
                typer.echo(f"{svc.name}: port unchanged ({port})")
                return
            old = svc.port
            update_port(config, svc.name, port)
        typer.echo(f"{svc.name}: saved port {old} -> {port} (takes effect on next start/restart)")
    except LockTimeout as exc:
        _fail(str(exc))
    except ConfigError as exc:
        _fail(str(exc))


@service_app.command("start")
def start(
    service: ServiceName | None = typer.Argument(None, help="Service to start."),
    all_services: bool = typer.Option(False, "--all", help="Start all managed services."),
    port: int | None = typer.Option(
        None, "--port", min=1, max=65535, help="Bind this port for the launched instance only; saved config is unchanged."
    ),
) -> None:
    """Start one service in the background, or all services with --all."""
    _select_target(service, all_services)
    if all_services:
        _unimplemented("start --all")
    try:
        with file_lock(lock_path()):
            config = load_config(config_path())
            svc = _require_configured(config, service.value)
            result = start_service(service.value, svc, config_dir=config.path.resolve().parent, port_override=port)
    except (ConfigError, LockTimeout) as exc:
        _fail(str(exc))
    if not result.ok:
        _fail(result.message)
    typer.echo(result.message)


@service_app.command("stop")
def stop(
    service: ServiceName | None = typer.Argument(None, help="Service to stop."),
    all_services: bool = typer.Option(False, "--all", help="Stop all managed services."),
) -> None:
    """Stop one running service, or all services with --all."""
    _select_target(service, all_services)
    if all_services:
        _unimplemented("stop --all")
    try:
        with file_lock(lock_path()):
            result = stop_service(service.value)
    except LockTimeout as exc:
        _fail(str(exc))
    if not result.ok:
        _fail(result.message)
    typer.echo(result.message)


@service_app.command("restart")
def restart(service: ServiceName) -> None:
    """Restart one service using its saved configuration."""
    try:
        with file_lock(lock_path()):
            config = load_config(config_path())
            svc = _require_configured(config, service.value)
            result = restart_service(service.value, svc, config_dir=config.path.resolve().parent)
    except (ConfigError, LockTimeout) as exc:
        _fail(str(exc))
    if not result.ok:
        _fail(result.message)
    typer.echo(result.message)


def _status_label(probe: Probe | None) -> str:
    return {
        None: "stopped",
        Probe.RUNNING: "running",
        Probe.NOT_RUNNING: "stopped",
        Probe.MISMATCH: "stopped (pid reused)",
        Probe.UNKNOWN: "unknown",
    }[probe]


def _collect_status() -> tuple[State, dict[str, tuple[Probe, RuntimeRecord]]]:
    """Load state under the lock, probe records, prune stale entries."""
    try:
        with file_lock(lock_path()):
            state = load_state(state_dir())
            probes = refresh(state)
            return state, probes
    except LockTimeout as exc:
        _fail(str(exc))


@service_app.command("status")
def status(
    service: ServiceName | None = typer.Argument(None, help="Service to inspect; omit for all."),
) -> None:
    """Show runtime status for one service or all services."""
    try:
        config = load_config(config_path())
    except ConfigError:
        config = None  # status still works without saved configuration
    state, probes = _collect_status()
    if state.warning:
        typer.echo(f"warning: {state.warning}", err=True)

    if service:
        probe, rec = probes.get(service.value, (None, None))
        saved = config.services.get(service.value) if config else None
        typer.echo(f"service: {service.value}")
        typer.echo(f"state: {_status_label(probe)}")
        if saved:
            typer.echo(f"saved: {saved.host}:{saved.port}")
        else:
            typer.echo("saved: (not configured)")
        if rec and probe in (Probe.RUNNING, Probe.UNKNOWN):
            typer.echo(f"active: {rec.host}:{rec.port}")
            typer.echo(f"pid: {rec.pid}")
            typer.echo(f"started: {rec.started_at}")
            typer.echo(f"command: {' '.join(rec.command)}")
            typer.echo(f"log: {rec.log_file}")
        else:
            typer.echo("active: -")
        typer.echo("ready: unknown")  # readiness checking lands with start
        return

    rows = []
    for name in SERVICES:
        probe, rec = probes.get(name, (None, None))
        saved = config.services.get(name) if config else None
        verified = probe in (Probe.RUNNING, Probe.UNKNOWN)
        rows.append(
            [
                name,
                _status_label(probe),
                str(rec.pid) if rec and verified else "-",
                f"{saved.host}:{saved.port}" if saved else "-",
                f"{rec.host}:{rec.port}" if rec and verified else "-",
            ]
        )
    typer.echo(_table(rows, ["SERVICE", "STATE", "PID", "SAVED", "ACTIVE"]))


@service_app.command("logs")
def logs(
    service: ServiceName,
    follow: bool = typer.Option(False, "--follow", help="Keep printing new log lines until interrupted."),
) -> None:
    """Print the last 200 log lines for a service; --follow streams new lines."""
    state = load_state(state_dir())
    rec = state.records.get(service.value)
    path = log_path_for(service.value, rec.log_file if rec else None, logs_dir())
    if not path.is_file():
        _fail(f"no log file for '{service.value}' at {path} — has it been started?")
    for line in tail_lines(path):
        typer.echo(line.decode("utf-8", "replace"))
    if follow:
        typer.echo(f"-- following {path} (Ctrl+C to stop; the service keeps running) --", err=True)
        # only the viewer stops on Ctrl+C; the managed service is untouched
        with contextlib.suppress(KeyboardInterrupt):
            follow_log(path, lambda chunk: typer.echo(chunk.decode("utf-8", "replace"), nl=False))
