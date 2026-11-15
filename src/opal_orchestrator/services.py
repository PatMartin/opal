"""Registry of the managed OPAL services and their launch conventions.

Every service runs as ``<python> -m <module>`` (equivalently its ``*-svc``
console script). Host/port are injected through each service's own
environment variables — this is the single documented injection mechanism:

- listen -> OPAL_LISTENER_HOST / OPAL_LISTENER_PORT
- look   -> OPAL_LOOK_HOST / OPAL_LOOK_PORT
- say    -> OPAL_SAY_HOST / OPAL_SAY_PORT
- think  -> OPAL_THINK_HOST / OPAL_THINK_PORT

Injected values override any matching keys in a service's ``env`` map, so
``opal service update --port`` and ``start --port`` always take effect.

Default saved ports are chosen so all four services can run together
(listen and look both upstream-default to 8000; look is moved to 8002).
"""

from __future__ import annotations

from typing import NamedTuple


class ServiceSpec(NamedTuple):
    module: str
    env_prefix: str
    default_port: int


SERVICES: dict[str, ServiceSpec] = {
    # look ships main.py (no __main__.py): launch as `-m opal_look.main`
    "look": ServiceSpec("opal_look.main", "OPAL_LOOK_", 8002),
    "listen": ServiceSpec("opal_listener", "OPAL_LISTENER_", 8000),
    "say": ServiceSpec("opal_say", "OPAL_SAY_", 8001),
    "think": ServiceSpec("opal_think", "OPAL_THINK_", 8080),
}

SERVICE_NAMES: tuple[str, ...] = tuple(SERVICES)
