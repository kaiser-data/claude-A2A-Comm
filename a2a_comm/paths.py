"""Filesystem layout for a2a-comm state.

All state lives under a single data home so tests can redirect it with
the A2A_COMM_HOME environment variable.
"""

import os
from pathlib import Path

DEFAULT_PORT = 8765
ENV_HOME = "A2A_COMM_HOME"
ENV_PORT = "A2A_COMM_PORT"
ENV_NAME = "A2A_NAME"
ENV_HUB_URL = "A2A_HUB_URL"
ENV_TOKEN = "A2A_TOKEN"
IDENTITY_FILENAME = ".a2a-identity"


def data_home() -> Path:
    override = os.environ.get(ENV_HOME)
    return Path(override) if override else Path.home() / ".a2a-comm"


def hub_port() -> int:
    raw = os.environ.get(ENV_PORT, "")
    try:
        return int(raw) if raw else DEFAULT_PORT
    except ValueError:
        return DEFAULT_PORT


def hub_file() -> Path:
    return data_home() / "hub.json"


def hub_log_file() -> Path:
    return data_home() / "hub.log"


def registry_file() -> Path:
    return data_home() / "registry.json"


def inbox_file(agent_name: str) -> Path:
    return data_home() / "inboxes" / f"{agent_name}.jsonl"


def cursor_file(agent_name: str) -> Path:
    return data_home() / "cursors" / f"{agent_name}.json"


def task_file(task_id: str) -> Path:
    return data_home() / "tasks" / f"{task_id}.json"


def ensure_dirs() -> None:
    home = data_home()
    for sub in ("inboxes", "cursors", "tasks"):
        (home / sub).mkdir(parents=True, exist_ok=True)
