"""Minimal fixture service: reads its port from any known env var, binds it, logs, idles.

Used by lifecycle tests. Prints a startup line, accepts-and-closes TCP
connections so readiness probes see a listener, and runs until signaled.
"""

from __future__ import annotations

import os
import socket
import sys
import time

PORT_VARS = ("TOY_PORT", "OPAL_LOOK_PORT", "OPAL_LISTENER_PORT", "OPAL_SAY_PORT", "OPAL_THINK_PORT")


def main() -> int:
    port = None
    for var in PORT_VARS:
        if os.environ.get(var):
            port = int(os.environ[var])
            break
    host_vars = ("TOY_HOST", "OPAL_LOOK_HOST", "OPAL_LISTENER_HOST", "OPAL_SAY_HOST", "OPAL_THINK_HOST")
    host = next((os.environ[v] for v in host_vars if os.environ.get(v)), "127.0.0.1")
    if os.environ.get("TOY_IGNORE_SIGTERM") and os.name != "nt":
        import signal

        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if os.environ.get("TOY_SPAWN_CHILD"):
        import subprocess

        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"])
        print(f"toy-service spawned child pid={child.pid}", flush=True)
    for var in os.environ:
        if var == "TOY_PID_FILE" or var.endswith("_PID_FILE"):
            try:
                from pathlib import Path

                Path(os.environ[var]).parent.mkdir(parents=True, exist_ok=True)
                Path(os.environ[var]).write_text(str(os.getpid()))
            except OSError:
                pass
            break
    print(f"toy-service starting host={host} port={port} pid={os.getpid()}", flush=True)
    if port is None:
        while True:
            time.sleep(3600)
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            sock.listen()
            print(f"toy-service listening on {host}:{port}", flush=True)
            http = bool(os.environ.get("TOY_HTTP"))
            while True:
                conn, _ = sock.accept()
                if http:
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                conn.close()
    except OSError as exc:
        print(f"toy-service bind failed: {exc}", flush=True)
        return 3


if __name__ == "__main__":
    sys.exit(main())
