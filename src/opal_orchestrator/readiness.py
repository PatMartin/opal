"""Bounded readiness checks.

A pid being alive never implies readiness. Two probe kinds:

- TCP connect to host:port — proves something is accepting connections.
  Labeled "listening": it does NOT prove the application is ready.
- HTTP GET of a configured ``ready_path`` — proves the service's own
  readiness endpoint returns 200 (e.g. ``/api/v1/health/ready``).
  Labeled "http".
"""

from __future__ import annotations

import socket
import urllib.error
import urllib.request

READINESS_TIMEOUT_SECONDS = 15.0


def tcp_ready(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_ready(host: str, port: int, path: str, timeout: float = 2.0) -> bool:
    url = f"http://{host}:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return False  # endpoint answered but not ready (e.g. 503)
    except OSError:
        return False


def check_readiness(host: str, port: int, ready_path: str | None) -> tuple[bool, str]:
    """(ready, method) — method is what the result actually means."""
    if ready_path:
        return http_ready(host, port, ready_path), f"http GET {ready_path}"
    return tcp_ready(host, port), "tcp accept"
