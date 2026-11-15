"""opal — local orchestrator for the OPAL suite services (look, listen, say, think)."""

from __future__ import annotations

from enum import StrEnum

import typer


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


def _unimplemented(command: str) -> None:
    typer.echo(f"opal service {command}: not implemented yet", err=True)
    raise typer.Exit(code=1)


def _select_target(service: ServiceName | None, all_services: bool) -> None:
    """Enforce 'exactly one of SERVICE or --all' for start/stop."""
    if service is None and not all_services:
        raise typer.BadParameter("provide a SERVICE name or --all")
    if service is not None and all_services:
        raise typer.BadParameter("SERVICE and --all are mutually exclusive")


@service_app.command("list")
def list_cmd() -> None:
    """List managed services with saved and active settings."""
    _unimplemented("list")


@service_app.command("show")
def show(service: ServiceName) -> None:
    """Show saved configuration and runtime state for one service."""
    _unimplemented("show")


@service_app.command("update")
def update(
    service: ServiceName,
    port: int = typer.Option(..., "--port", min=1, max=65535, help="New saved port (applies on next start/restart)."),
) -> None:
    """Update a service's saved configuration."""
    _unimplemented("update")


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
    _unimplemented("start")


@service_app.command("stop")
def stop(
    service: ServiceName | None = typer.Argument(None, help="Service to stop."),
    all_services: bool = typer.Option(False, "--all", help="Stop all managed services."),
) -> None:
    """Stop one running service, or all services with --all."""
    _select_target(service, all_services)
    _unimplemented("stop")


@service_app.command("restart")
def restart(service: ServiceName) -> None:
    """Restart one service using its saved configuration."""
    _unimplemented("restart")


@service_app.command("status")
def status(
    service: ServiceName | None = typer.Argument(None, help="Service to inspect; omit for all."),
) -> None:
    """Show runtime status for one service or all services."""
    _unimplemented("status")


@service_app.command("logs")
def logs(
    service: ServiceName,
    follow: bool = typer.Option(False, "--follow", help="Keep printing new log lines until interrupted."),
) -> None:
    """Print recent log output for a service; --follow streams new lines."""
    _unimplemented("logs")
