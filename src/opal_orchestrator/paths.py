"""Deterministic configuration and runtime-state locations.

Precedence:
- config file: ``$OPAL_CONFIG`` if set, else ``./opal.yaml`` in the current directory.
- state dir:   ``$OPAL_STATE_DIR`` if set, else ``.opal/`` next to the config file.
"""

from __future__ import annotations

import os
from pathlib import Path

CONFIG_ENV = "OPAL_CONFIG"
STATE_ENV = "OPAL_STATE_DIR"
CONFIG_FILENAME = "opal.yaml"
STATE_DIRNAME = ".opal"


def config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    return Path.cwd() / CONFIG_FILENAME


def state_dir() -> Path:
    override = os.environ.get(STATE_ENV)
    if override:
        return Path(override).expanduser()
    return config_path().resolve().parent / STATE_DIRNAME


def lock_path() -> Path:
    return state_dir() / "opal.lock"


def logs_dir() -> Path:
    return state_dir() / "logs"
