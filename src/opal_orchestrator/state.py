"""Runtime state: which processes opal launched and how to verify them.

Stored at ``<state dir>/state.json``. Written atomically (temp + replace)
under the opal lock. A corrupt file is quarantined next to the original
and treated as empty rather than crashing.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

STATE_VERSION = 1


@dataclass
class RuntimeRecord:
    """Everything needed to verify ownership of a launched process."""

    pid: int
    create_time: int | None
    host: str
    port: int
    command: list[str]
    cwd: str | None
    started_at: str
    log_file: str
    # The real serving process when it differs from the spawned launcher
    # (Windows venv python.exe is a shim). Tracked via each service's own
    # pidfile; probed for liveness and signaled on Windows stop.
    server_pid: int | None = None
    server_create_time: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuntimeRecord:
        return cls(
            pid=int(data["pid"]),
            create_time=data.get("create_time"),
            server_pid=data.get("server_pid"),
            server_create_time=data.get("server_create_time"),
            host=str(data.get("host", "")),
            port=int(data.get("port", 0)),
            command=list(data.get("command", [])),
            cwd=data.get("cwd"),
            started_at=str(data.get("started_at", "")),
            log_file=str(data.get("log_file", "")),
        )


@dataclass
class State:
    path: Path
    records: dict[str, RuntimeRecord] = field(default_factory=dict)
    warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"version": STATE_VERSION, "services": {k: asdict(v) for k, v in self.records.items()}}


def state_path(state_dir: Path) -> Path:
    return state_dir / "state.json"


def load_state(state_dir: Path) -> State:
    path = state_path(state_dir)
    state = State(path=path)
    if not path.is_file():
        return state
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        services = raw.get("services", {}) if isinstance(raw, dict) else {}
        state.records = {name: RuntimeRecord.from_dict(rec) for name, rec in services.items()}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        quarantine = path.with_name(f"{path.name}.corrupt")
        try:
            os.replace(path, quarantine)
            state.warning = f"state file was corrupt and was moved to {quarantine} ({exc})"
        except OSError:
            state.warning = f"state file is corrupt and could not be moved aside ({exc})"
    return state


def save_state(state: State) -> None:
    state.path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state.to_dict(), indent=2) + "\n"
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=state.path.parent, prefix=state.path.name + ".", suffix=".tmp", delete=False
        ) as tmp:
            tmp_name = tmp.name
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, state.path)
    except OSError as exc:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)
        raise RuntimeError(f"failed to write state file {state.path}: {exc}") from exc


def new_record(
    *,
    pid: int,
    create_time: int | None,
    host: str,
    port: int,
    command: list[str],
    cwd: str | None,
    log_file: str,
    server_pid: int | None = None,
    server_create_time: int | None = None,
) -> RuntimeRecord:
    return RuntimeRecord(
        pid=pid,
        create_time=create_time,
        host=host,
        server_pid=server_pid,
        server_create_time=server_create_time,
        port=port,
        command=command,
        cwd=cwd,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        log_file=log_file,
    )
