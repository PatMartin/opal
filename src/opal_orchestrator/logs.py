"""Log viewing: bounded tail plus follow-by-polling.

stdout/stderr are already appended to <state>/logs/<name>.log at spawn,
so viewing is plain file reads — nothing the service writes can block us.
"""

from __future__ import annotations

import time
from pathlib import Path

# Default historical window shown by `opal service logs` (documented bound).
LOG_TAIL_LINES = 200
FOLLOW_POLL_SECONDS = 0.5


def log_path_for(name: str, recorded: str | None, logs_dir: Path) -> Path:
    return Path(recorded) if recorded else logs_dir / f"{name}.log"


def tail_lines(path: Path, count: int = LOG_TAIL_LINES) -> list[bytes]:
    data = path.read_bytes()
    lines = data.splitlines()
    return lines[-count:] if len(lines) > count else lines


def follow(path: Path, emit) -> None:
    """Print appended bytes until interrupted (Ctrl+C exits the viewer only)."""
    offset = path.stat().st_size
    while True:
        try:
            time.sleep(FOLLOW_POLL_SECONDS)
            size = path.stat().st_size
            if size < offset:  # rotated/truncated
                offset = 0
            if size > offset:
                with open(path, "rb") as fh:
                    fh.seek(offset)
                    chunk = fh.read(size - offset)
                offset = size
                emit(chunk)
        except FileNotFoundError:
            time.sleep(FOLLOW_POLL_SECONDS)
