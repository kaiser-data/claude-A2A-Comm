"""File-backed storage: agent registry, inboxes, read cursors, tasks.

The hub daemon is the only writer of registry, inboxes, and tasks; CLI
readers touch only their own cursor file. Writes are atomic
(tmp + rename) and appends are serialized with an fcntl lock so
concurrent hub threads cannot interleave lines.
"""

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import paths
from .protocol import now_iso


def _read_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


VALID_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789-_")


def is_valid_agent_name(name: str) -> bool:
    return bool(name) and len(name) <= 64 and all(c in VALID_NAME_CHARS for c in name.lower())


# --- registry -----------------------------------------------------------


@contextmanager
def _registry_lock():
    """Serialize registry read-modify-write across hub threads/processes."""
    paths.data_home().mkdir(parents=True, exist_ok=True)
    with open(paths.data_home() / "registry.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def load_registry() -> dict:
    return _read_json(paths.registry_file(), {"agents": {}})


def register_agent(name: str, description: str, extra: dict | None = None) -> dict:
    with _registry_lock():
        registry = load_registry()
        entry = {
            "name": name,
            "description": description,
            "registered_at": now_iso(),
            **(extra or {}),
        }
        updated = {"agents": {**registry["agents"], name: entry}}
        _write_json_atomic(paths.registry_file(), updated)
        return entry


def unregister_agent(name: str) -> bool:
    with _registry_lock():
        registry = load_registry()
        if name not in registry["agents"]:
            return False
        remaining = {k: v for k, v in registry["agents"].items() if k != name}
        _write_json_atomic(paths.registry_file(), {"agents": remaining})
        return True


def get_agent(name: str) -> dict | None:
    return load_registry()["agents"].get(name)


def list_agents() -> list:
    return sorted(load_registry()["agents"].values(), key=lambda a: a["name"])


# --- inboxes ------------------------------------------------------------


def append_inbox(agent_name: str, record: dict) -> None:
    path = paths.inbox_file(agent_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with open(path, "a", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            fh.write(line + "\n")
            fh.flush()
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def read_inbox(agent_name: str) -> list:
    path = paths.inbox_file(agent_name)
    if not path.exists():
        return []
    messages = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                messages.append(json.loads(stripped))
            except json.JSONDecodeError:
                continue
    return messages


def get_cursor(agent_name: str) -> int:
    data = _read_json(paths.cursor_file(agent_name), {"read": 0})
    read = data.get("read", 0)
    return read if isinstance(read, int) and read >= 0 else 0


def set_cursor(agent_name: str, read_count: int) -> None:
    _write_json_atomic(paths.cursor_file(agent_name), {"read": read_count})


def unread_messages(agent_name: str) -> list:
    return read_inbox(agent_name)[get_cursor(agent_name):]


# --- tasks --------------------------------------------------------------


def save_task(task: dict) -> None:
    _write_json_atomic(paths.task_file(task["id"]), task)


def load_task(task_id: str) -> dict | None:
    # uuid-shaped ids only, so a hostile id can't traverse out of tasks/
    if not is_valid_agent_name(task_id.replace("-", "")):
        return None
    return _read_json(paths.task_file(task_id), None)


def prune_tasks(older_than_days: float) -> int:
    """Delete task files older than the cutoff; return how many were removed.

    Inbox JSONL files are left untouched: they are compact append-only text,
    and rewriting them would invalidate index-based read cursors held by
    remote clients.
    """
    tasks_dir = paths.data_home() / "tasks"
    if not tasks_dir.is_dir():
        return 0
    cutoff = time.time() - older_than_days * 86400
    removed = 0
    for entry in tasks_dir.iterdir():
        if not entry.is_file() or entry.suffix != ".json":
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except FileNotFoundError:
            continue
    return removed


# --- hub metadata -------------------------------------------------------


def save_hub_info(info: dict) -> None:
    _write_json_atomic(paths.hub_file(), info)


def load_hub_info() -> dict | None:
    return _read_json(paths.hub_file(), None)


def clear_hub_info() -> None:
    try:
        os.unlink(paths.hub_file())
    except FileNotFoundError:
        pass
