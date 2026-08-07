#!/usr/bin/env python3
"""Assert that a cross-vendor A2A conversation actually happened.

Reads the hub's own state under A2A_COMM_HOME directly -- no HTTP, no
imports from a2a_comm -- so it checks what was really persisted rather
than what the runner believes it saw.
"""

import argparse
import json
import sys
from pathlib import Path


def load_registry(home: Path) -> dict:
    """Return the registry's agents mapping, or {} if unreadable."""
    try:
        raw = (home / "registry.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        return json.loads(raw).get("agents", {})
    except json.JSONDecodeError:
        return {}


def read_inbox(home: Path, name: str) -> list[dict]:
    """Return every message record in an agent's inbox, oldest first."""
    path = home / "inboxes" / f"{name}.jsonl"
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            records.append(json.loads(stripped))
        except json.JSONDecodeError:
            continue
    return records


def verify(home: Path, agents: list[str], min_each: int) -> list[str]:
    """Check a finished conversation. Returns failure strings; [] means pass."""
    failures: list[str] = []
    registered = load_registry(home)
    for name in agents:
        if name not in registered:
            failures.append(f"{name}: not in registry")

    known = set(agents)
    for name in agents:
        messages = read_inbox(home, name)
        if len(messages) < min_each:
            failures.append(
                f"{name}: received {len(messages)} message(s), "
                f"expected at least {min_each}"
            )
        for index, record in enumerate(messages):
            label = f"{name}[{index}]"
            sender = record.get("from")
            if sender not in known or sender == name:
                failures.append(
                    f"{label}: bad sender {sender!r} "
                    f"(expected one of {sorted(known - {name})})"
                )
            if not str(record.get("text", "")).strip():
                failures.append(f"{label}: empty message text")
            task_id = record.get("taskId")
            if not task_id or not (home / "tasks" / f"{task_id}.json").exists():
                failures.append(f"{label}: no task file for taskId {task_id!r}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify an A2A conversation")
    parser.add_argument("--home", required=True, help="A2A_COMM_HOME of the run")
    parser.add_argument("--agents", required=True, nargs="+", help="agent names")
    parser.add_argument(
        "--min-each",
        type=int,
        default=1,
        help="minimum messages each agent must have received",
    )
    args = parser.parse_args(argv)

    home = Path(args.home)
    failures = verify(home, args.agents, args.min_each)
    if failures:
        print(f"FAIL — {len(failures)} problem(s):", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1

    total = sum(len(read_inbox(home, name)) for name in args.agents)
    print(
        f"PASS — {len(args.agents)} agents, "
        f"{total} messages delivered with valid provenance"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
