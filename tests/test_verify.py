"""Tests for demo/verify.py, the cross-vendor conversation asserter."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo"
sys.path.insert(0, str(DEMO_DIR))

import verify  # noqa: E402


def write_state(home: Path, agents: list[str], messages: list[dict]) -> None:
    """Build a synthetic hub state directory."""
    (home / "inboxes").mkdir(parents=True, exist_ok=True)
    (home / "tasks").mkdir(parents=True, exist_ok=True)
    registry = {
        "agents": {
            name: {
                "name": name,
                "description": "",
                "registered_at": "2026-01-01T00:00:00Z",
            }
            for name in agents
        }
    }
    (home / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    for msg in messages:
        inbox = home / "inboxes" / f"{msg['to']}.jsonl"
        with open(inbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(msg) + "\n")
        (home / "tasks" / f"{msg['taskId']}.json").write_text("{}", encoding="utf-8")


def msg(sender: str, to: str, text: str = "hi", task_id: str | None = None) -> dict:
    return {
        "id": f"m-{sender}-{to}-{text}",
        "ts": "2026-01-01T00:00:00Z",
        "from": sender,
        "to": to,
        "text": text,
        "taskId": task_id or f"t-{sender}-{to}-{text}",
        "messageId": "x",
    }


class VerifyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_passes_on_a_complete_two_way_conversation(self):
        write_state(
            self.home, ["alice", "bob"], [msg("alice", "bob"), msg("bob", "alice")]
        )
        self.assertEqual(verify.verify(self.home, ["alice", "bob"], 1), [])

    def test_fails_when_an_agent_is_missing_from_the_registry(self):
        write_state(self.home, ["alice"], [msg("alice", "bob")])
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("registry" in f for f in failures), failures)

    def test_fails_when_one_side_never_replied(self):
        write_state(self.home, ["alice", "bob"], [msg("alice", "bob")])
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("alice" in f and "1" in f for f in failures), failures)

    def test_fails_when_sender_is_unknown(self):
        write_state(
            self.home, ["alice", "bob"], [msg("unknown", "bob"), msg("bob", "alice")]
        )
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("unknown" in f for f in failures), failures)

    def test_fails_on_empty_message_text(self):
        write_state(
            self.home,
            ["alice", "bob"],
            [msg("alice", "bob", text=""), msg("bob", "alice")],
        )
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("empty" in f for f in failures), failures)

    def test_fails_when_task_file_is_missing(self):
        write_state(
            self.home, ["alice", "bob"], [msg("alice", "bob"), msg("bob", "alice")]
        )
        (self.home / "tasks" / "t-alice-bob-hi.json").unlink()
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("task" in f for f in failures), failures)


if __name__ == "__main__":
    unittest.main()
