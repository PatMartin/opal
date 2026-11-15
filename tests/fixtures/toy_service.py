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
            while True:
                conn, _ = sock.accept()
                conn.close()
    except OSError as exc:
        print(f"toy-service bind failed: {exc}", flush=True)
        return 3


if __name__ == "__main__":
    sys.exit(main())
