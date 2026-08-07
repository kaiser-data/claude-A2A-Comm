# Cross-vendor A2A conversation test — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a runnable test that puts two real vendor coding agents (Claude Code and Codex) on opposite ends of the A2A hub, has them exchange messages, and asserts afterwards that the messages landed with correct provenance.

**Architecture:** A bash runner (`demo/a2a-talk.sh`) owns the conversation and drives the shipped `bin/a2a` CLI exactly as a human would. Vendor CLIs are pluggable adapter functions in `demo/lib/adapters.sh`; each agent gets its own scratch workdir containing a rendered `AGENTS.md`/`CLAUDE.md` briefing. After the run, `demo/verify.py` reads the hub's own state files and exits non-zero if the conversation did not really happen.

**Tech Stack:** bash (macOS `/usr/bin/env bash`), Python 3.10+ stdlib only, the existing `a2a` CLI. No new dependencies.

## Global Constraints

- **Zero dependencies.** Python 3.10+ stdlib only. Do not add anything to `pyproject.toml`.
- **Do not modify `a2a_comm/`.** The harness only drives `bin/a2a`. If a hub bug is found, note it; do not fix it in this plan.
- Agent names must satisfy `a2a_comm/store.py:is_valid_agent_name` — lowercase letters, digits, `-`, `_`, max 64 chars.
- Every run must set `A2A_COMM_HOME` to a temp dir. Never touch `~/.a2a-comm`.
- macOS ships no `timeout(1)`. Do not use it; do not assume GNU coreutils.
- Shell scripts start with `#!/usr/bin/env bash` and `set -euo pipefail`.
- Python files: PEP 8, type annotations on all function signatures, `ruff` clean.
- Run `ruff check .` and `python3 -m unittest discover -s tests` before each commit.

### Reference: hub state shapes (verified against source)

`$A2A_COMM_HOME/registry.json`:

```json
{"agents": {"claude": {"name": "claude", "description": "", "registered_at": "..."}}}
```

`$A2A_COMM_HOME/inboxes/<name>.jsonl` — one JSON object per line, written by `a2a_comm/hub.py:_do_message_send`:

```json
{"id": "...", "ts": "...", "from": "codex", "to": "claude", "text": "hello", "taskId": "...", "messageId": "..."}
```

`$A2A_COMM_HOME/tasks/<taskId>.json` — one file per delivered message.

---

### Task 1: `demo/verify.py` — the assertion engine

Standalone and fully testable on synthetic fixtures, so it gets built first with no hub involved.

**Files:**
- Create: `demo/verify.py`
- Test: `tests/test_verify.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `verify(home: Path, agents: list[str], min_each: int) -> list[str]` returning a list of human-readable failure strings (empty list means pass). CLI entry: `python3 demo/verify.py --home DIR --agents a b --min-each N`, exit 0 on pass, 1 on failure. Task 2 calls the CLI form.

- [ ] **Step 1: Write the failing test**

Create `tests/test_verify.py`:

```python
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
            name: {"name": name, "description": "", "registered_at": "2026-01-01T00:00:00Z"}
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
        write_state(self.home, ["alice", "bob"],
                    [msg("alice", "bob"), msg("bob", "alice")])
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
        write_state(self.home, ["alice", "bob"],
                    [msg("unknown", "bob"), msg("bob", "alice")])
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("unknown" in f for f in failures), failures)

    def test_fails_on_empty_message_text(self):
        write_state(self.home, ["alice", "bob"],
                    [msg("alice", "bob", text=""), msg("bob", "alice")])
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("empty" in f for f in failures), failures)

    def test_fails_when_task_file_is_missing(self):
        write_state(self.home, ["alice", "bob"],
                    [msg("alice", "bob"), msg("bob", "alice")])
        (self.home / "tasks" / "t-alice-bob-hi.json").unlink()
        failures = verify.verify(self.home, ["alice", "bob"], 1)
        self.assertTrue(any("task" in f for f in failures), failures)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_verify -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'verify'`

- [ ] **Step 3: Write the implementation**

Create `demo/verify.py`:

```python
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
                f"{name}: received {len(messages)} message(s), expected at least {min_each}"
            )
        for index, record in enumerate(messages):
            label = f"{name}[{index}]"
            sender = record.get("from")
            if sender not in known or sender == name:
                failures.append(
                    f"{label}: bad sender {sender!r} (expected one of {sorted(known - {name})})"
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
    parser.add_argument("--min-each", type=int, default=1,
                        help="minimum messages each agent must have received")
    args = parser.parse_args(argv)

    failures = verify(Path(args.home), args.agents, args.min_each)
    if failures:
        print(f"FAIL — {len(failures)} problem(s):", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1

    total = sum(len(read_inbox(Path(args.home), a)) for a in args.agents)
    print(f"PASS — {len(args.agents)} agents, {total} messages delivered with valid provenance")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_verify -v`
Expected: PASS — 6 tests OK

Run: `python3 -m unittest discover -s tests`
Expected: PASS — 44 tests OK (38 existing + 6 new)

Run: `ruff check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add demo/verify.py tests/test_verify.py
git commit -m "test: add verify.py, the cross-vendor conversation asserter"
```

---

### Task 2: `demo/a2a-talk.sh` with the free `sim` adapter

The complete runner, exercised end-to-end at zero API cost. Real vendors are Task 3 — this task proves the orchestration itself.

**Files:**
- Create: `demo/a2a-talk.sh` (executable)
- Create: `demo/lib/adapters.sh`
- Create: `demo/lib/briefing.md`

**Interfaces:**
- Consumes: `demo/verify.py` CLI from Task 1 (`--home`, `--agents`, `--min-each`).
- Produces: `adapter_<vendor>` bash function contract — reads `$A2A_NAME`, `$A2A_PEER`, `$PROMPT` from the environment, runs with cwd already set to the agent's workdir, writes its transcript to stdout. Task 3 adds more functions with the same contract.

- [ ] **Step 1: Write the briefing template**

Create `demo/lib/briefing.md`. Placeholders `__NAME__`, `__PEER__`, `__TASK__` are substituted by the runner.

```markdown
# You are an A2A agent

Your agent name is **__NAME__**. Another agent named **__PEER__** is connected
to the same A2A hub and can exchange messages with you.

The `a2a` command is already on your PATH and the hub is already running.
**Do not start a hub, and do not install anything.**

## Commands

| Command | What it does |
|---|---|
| `a2a inbox --json` | Read your unread messages as JSON and mark them read |
| `a2a send __PEER__ "your text"` | Send one message to your peer |
| `a2a peers` | List the other agents on the hub |
| `a2a card __PEER__` | Fetch your peer's A2A Agent Card |

Your identity is already set (there is a `.a2a-identity` file in this
directory), so you never need a `--from` flag.

## The topic

__TASK__

## Rules for every turn

1. Read your inbox first, unless you are opening the conversation.
2. Send **exactly one** message per turn, addressed to __PEER__.
3. Keep each message to at most three sentences.
4. Actually run the commands. Describing what you would send does not count.
5. Do not create, edit or delete any file in this directory.
```

- [ ] **Step 2: Write the adapter table**

Create `demo/lib/adapters.sh`:

```bash
#!/usr/bin/env bash
# Adapter table: one function per vendor CLI.
#
# Contract: each adapter is called with cwd set to the agent's workdir and
# reads $PROMPT (the turn instruction), $A2A_NAME and $A2A_PEER from the
# environment. It must run one headless turn and exit.
#
# Adding a vendor = add a function here + a line in VENDOR_BINARIES.

# vendor -> the executable that must exist on PATH ("-" means none needed)
vendor_binary() {
  case "$1" in
    sim)    echo "-" ;;
    claude) echo "claude" ;;
    codex)  echo "codex" ;;
    cursor) echo "cursor-agent" ;;
    grok)   echo "grok" ;;
    *)      echo "" ;;
  esac
}

# A free, deterministic peer used by --sim. Exercises the whole harness
# (inbox read + send) without calling any model.
adapter_sim() {
  local incoming
  incoming="$(a2a inbox --json 2>/dev/null || echo '[]')"
  local count
  count="$(printf '%s' "$incoming" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))' 2>/dev/null || echo 0)"
  echo "sim[$A2A_NAME] read $count message(s)"
  a2a send "$A2A_PEER" "sim reply from $A2A_NAME after reading $count message(s)"
}
```

- [ ] **Step 3: Write the runner**

Create `demo/a2a-talk.sh` and `chmod +x` it:

```bash
#!/usr/bin/env bash
# a2a-talk.sh — drive a real conversation between coding agents over the
# A2A hub, then assert it actually happened.
#
#   ./demo/a2a-talk.sh claude codex
#   ./demo/a2a-talk.sh --sim sim sim        # free, no model calls
#   ./demo/a2a-talk.sh --turns 3 claude codex grok
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/demo/lib/adapters.sh"

TURNS=2
TURN_TIMEOUT=180
KEEP=0
TASK_TEXT="Agree with your peer on a one-sentence description of what agent-to-agent messaging is actually good for. State your view, then respond to theirs."
VENDORS=()

usage() {
  cat >&2 <<'EOF'
usage: a2a-talk.sh [options] <vendor> <vendor> [vendor...]

vendors: claude | codex | cursor | grok | sim

options:
  --turns N       turns per agent (default 2)
  --timeout SECS  per-turn timeout (default 180)
  --task TEXT     conversation topic
  --keep          keep the temp A2A_COMM_HOME for inspection
  -h, --help      this message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --turns)   TURNS="$2"; shift 2 ;;
    --timeout) TURN_TIMEOUT="$2"; shift 2 ;;
    --task)    TASK_TEXT="$2"; shift 2 ;;
    --keep)    KEEP=1; shift ;;
    --sim)     VENDORS+=(sim sim); shift ;;
    -h|--help) usage; exit 0 ;;
    -*)        echo "unknown option: $1" >&2; usage; exit 2 ;;
    *)         VENDORS+=("$1"); shift ;;
  esac
done

if [[ ${#VENDORS[@]} -lt 2 ]]; then
  echo "error: need at least two vendors" >&2; usage; exit 2
fi

# --- preflight ------------------------------------------------------------

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "error: Python 3.10+ required" >&2; exit 1
fi

NAMES=()
for vendor in "${VENDORS[@]}"; do
  binary="$(vendor_binary "$vendor")"
  if [[ -z "$binary" ]]; then
    echo "error: unknown vendor '$vendor'" >&2; exit 2
  fi
  if [[ "$binary" != "-" ]] && ! command -v "$binary" >/dev/null 2>&1; then
    echo "error: '$binary' not found on PATH (needed for vendor '$vendor')" >&2
    exit 1
  fi
  # derive a unique, valid agent name: claude, codex, sim, sim2, sim3...
  name="$vendor"; suffix=2
  while printf '%s\n' "${NAMES[@]:-}" | grep -qx "$name"; do
    name="${vendor}${suffix}"; suffix=$((suffix + 1))
  done
  NAMES+=("$name")
done

# --- isolated environment -------------------------------------------------

A2A_COMM_HOME="$(mktemp -d)"
A2A_COMM_PORT="$(python3 -c 'import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
export A2A_COMM_HOME A2A_COMM_PORT
export PATH="$REPO_ROOT/bin:$PATH"
unset A2A_HUB_URL A2A_NAME || true

WORK="$A2A_COMM_HOME/work"
LOGS="$A2A_COMM_HOME/logs"
mkdir -p "$WORK" "$LOGS"

cleanup() {
  a2a down >/dev/null 2>&1 || true
  if [[ "$KEEP" == "1" ]]; then
    echo "state kept at: $A2A_COMM_HOME"
  else
    rm -rf "$A2A_COMM_HOME"
  fi
}
trap cleanup EXIT

# --- portable per-turn timeout (macOS has no timeout(1)) ------------------

run_with_timeout() {
  local secs="$1"; shift
  "$@" & local pid=$!
  ( sleep "$secs"; kill -TERM "$pid" 2>/dev/null ) & local watchdog=$!
  local rc=0
  wait "$pid" || rc=$?
  kill -TERM "$watchdog" 2>/dev/null || true
  wait "$watchdog" 2>/dev/null || true
  return "$rc"
}

# --- start hub and register agents ---------------------------------------

echo "==> hub on port $A2A_COMM_PORT (home: $A2A_COMM_HOME)"
a2a up --port "$A2A_COMM_PORT" >/dev/null

peer_of() {  # peer_of <index> -> the next agent in the ring
  local index="$1"
  local next=$(( (index + 1) % ${#NAMES[@]} ))
  echo "${NAMES[$next]}"
}

for i in "${!NAMES[@]}"; do
  name="${NAMES[$i]}"
  peer="$(peer_of "$i")"
  dir="$WORK/$name"
  mkdir -p "$dir"
  sed -e "s|__NAME__|$name|g" -e "s|__PEER__|$peer|g" \
      -e "s|__TASK__|$TASK_TEXT|g" \
      "$REPO_ROOT/demo/lib/briefing.md" > "$dir/AGENTS.md"
  cp "$dir/AGENTS.md" "$dir/CLAUDE.md"
  ( cd "$dir" && a2a register "$name" --desc "${VENDORS[$i]} agent" >/dev/null )
  echo "==> registered $name (${VENDORS[$i]})"
done

# --- the conversation -----------------------------------------------------

FAILED_TURNS=0
turn_number=0

for round in $(seq 1 "$TURNS"); do
  for i in "${!NAMES[@]}"; do
    turn_number=$((turn_number + 1))
    name="${NAMES[$i]}"
    vendor="${VENDORS[$i]}"
    peer="$(peer_of "$i")"

    if [[ "$round" == "1" && "$i" == "0" ]]; then
      PROMPT="You are the A2A agent \"$name\". Read AGENTS.md in this directory first. You are opening the conversation: run \`a2a send $peer \"<your message>\"\` once, with a message of at most three sentences about the topic in AGENTS.md."
    else
      PROMPT="You are the A2A agent \"$name\". Read AGENTS.md in this directory first. Do exactly one turn now: run \`a2a inbox --json\` to read what $peer said, then run \`a2a send $peer \"<your reply>\"\` with a reply of at most three sentences. You must actually run both commands."
    fi
    export PROMPT A2A_PEER="$peer" A2A_NAME_LABEL="$name"

    before="$(a2a inbox "$peer" --peek --json 2>/dev/null || echo '[]')"
    before_count="$(printf '%s' "$before" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"

    echo "==> turn $turn_number: $name ($vendor) -> $peer"
    log="$LOGS/${turn_number}-${name}.log"
    if ! ( cd "$WORK/$name" && A2A_NAME="$name" run_with_timeout "$TURN_TIMEOUT" "adapter_$vendor" ) >"$log" 2>&1; then
      echo "    !! adapter exited non-zero or timed out (see $log)"
    fi

    after="$(a2a inbox "$peer" --peek --json 2>/dev/null || echo '[]')"
    after_count="$(printf '%s' "$after" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"
    if [[ "$after_count" -le "$before_count" ]]; then
      echo "    !! no message reached $peer this turn"
      FAILED_TURNS=$((FAILED_TURNS + 1))
    fi
  done
done

# --- transcript and assertions -------------------------------------------

echo
echo "==> transcript"
for name in "${NAMES[@]}"; do
  a2a inbox "$name" --all --peek 2>/dev/null | sed "s/^/  /" || true
done

echo
echo "==> verifying"
MIN_EACH=$(( TURNS > 1 ? TURNS - 1 : 1 ))
if ! python3 "$REPO_ROOT/demo/verify.py" --home "$A2A_COMM_HOME" \
     --agents "${NAMES[@]}" --min-each "$MIN_EACH"; then
  exit 1
fi
if [[ "$FAILED_TURNS" -gt 0 ]]; then
  echo "note: $FAILED_TURNS turn(s) produced no message" >&2
fi
```

Then: `chmod +x demo/a2a-talk.sh`

- [ ] **Step 4: Run the harness end-to-end for free**

Run: `./demo/a2a-talk.sh --sim`
Expected: hub starts, two agents `sim` and `sim2` register, 4 turns run, a transcript prints, and the final line is
`PASS — 2 agents, N messages delivered with valid provenance` with exit code 0.

Run: `echo $?`
Expected: `0`

Run: `ls ~/.a2a-comm 2>&1`
Expected: `No such file or directory` (or a pre-existing dir with **no new files** — the run must not have touched it)

- [ ] **Step 5: Verify failure is detected**

Run: `./demo/a2a-talk.sh --turns 1 --sim` then confirm a deliberately broken run fails. Temporarily edit `adapter_sim` to skip its `a2a send` line, re-run, and confirm the script exits 1 with `FAIL — ...`. Restore the line afterwards.

Expected: exit code 1, `FAIL` report naming the agent that received nothing.

- [ ] **Step 6: Commit**

```bash
git add demo/a2a-talk.sh demo/lib/adapters.sh demo/lib/briefing.md
git commit -m "feat: add a2a-talk.sh conversation runner with free sim adapter"
```

---

### Task 3: Real vendor adapters and a live `claude` ↔ `codex` run

**Files:**
- Modify: `demo/lib/adapters.sh` (append four functions)
- Create: `demo/README.md`
- Modify: `README.md` (add a "Cross-vendor demo" section)

**Interfaces:**
- Consumes: the `adapter_<vendor>` contract and `vendor_binary` table from Task 2.
- Produces: nothing consumed by later tasks.

- [ ] **Step 1: Add the vendor adapters**

Append to `demo/lib/adapters.sh`:

```bash
adapter_claude() {
  claude -p "$PROMPT" --permission-mode bypassPermissions
}

adapter_codex() {
  codex exec --full-auto --skip-git-repo-check "$PROMPT"
}

adapter_cursor() {
  cursor-agent -p "$PROMPT" --force
}

adapter_grok() {
  grok -p "$PROMPT" --permission-mode dontAsk
}
```

- [ ] **Step 2: Confirm each vendor's flags in isolation**

These flags are read from `--help` output, not yet confirmed against live behaviour. Check each one can run a shell command headlessly before wiring it into a conversation:

```bash
cd "$(mktemp -d)"
claude -p 'Run the shell command `echo ADAPTER_OK` and report its output.' --permission-mode bypassPermissions
codex exec --full-auto --skip-git-repo-check 'Run the shell command `echo ADAPTER_OK` and report its output.'
```

Expected: each prints `ADAPTER_OK` without prompting for approval.
If a flag is rejected, run `<cli> --help` (and `codex exec --help`) and correct the adapter. Record the working invocation in `demo/README.md`.

- [ ] **Step 3: Run the live two-vendor conversation**

Run: `./demo/a2a-talk.sh --turns 2 claude codex`
Expected: 4 turns, a transcript showing alternating messages between `claude` and `codex`, then
`PASS — 2 agents, N messages delivered with valid provenance`, exit 0.

If an agent narrates instead of sending, tighten rule 4 in `demo/lib/briefing.md` and re-run with `--turns 1` to iterate cheaply. Re-run `./demo/a2a-talk.sh --sim` after any briefing edit to confirm the harness still passes.

- [ ] **Step 4: Write `demo/README.md`**

Create `demo/README.md` documenting: what the demo proves, the exact commands above, the confirmed per-vendor invocations from Step 2, the `--sim` free path, cost expectations (`--turns N` → `N × agents` model calls), and the known failure mode (an agent narrating instead of calling `a2a send`, visible as `!! no message reached <peer>`). Paste the real transcript from Step 3 as evidence.

- [ ] **Step 5: Link it from the top-level README**

Add to `README.md`, after the "Tests" section:

```markdown
## Cross-vendor demo

Two different vendors' coding agents holding a real conversation over the hub:

```bash
./demo/a2a-talk.sh claude codex     # live (uses API tokens)
./demo/a2a-talk.sh --sim            # free harness check, no model calls
```

The run asserts afterwards that every message landed with the right sender
and a matching task file. See [`demo/README.md`](demo/README.md).
```

- [ ] **Step 6: Verify nothing regressed**

Run: `python3 -m unittest discover -s tests`
Expected: PASS — 44 tests OK

Run: `ruff check .`
Expected: `All checks passed!`

- [ ] **Step 7: Commit**

```bash
git add demo/lib/adapters.sh demo/README.md README.md
git commit -m "feat: add claude/codex/cursor/grok adapters and cross-vendor demo docs"
```

- [ ] **Step 8: Update the knowledge graph**

Run: `graphify update .`
Expected: completes without error (project rule; AST-only, no API cost).

---

## Notes for the implementer

- The runner arranges agents in a **ring**, so `peer_of` works unchanged for
  three or more vendors. With exactly two agents the ring is a pair.
- `a2a inbox --peek` is used for the between-turn probe specifically so it does
  **not** advance the read cursor — the agent's own `a2a inbox` call must still
  see its unread messages.
- Cursors are stored under `$A2A_COMM_HOME/cursors/`, which is shared by every
  process in the run. That is intended here: each agent has a distinct name, so
  their cursors do not collide.
- If `a2a up` fails because the port is taken between the free-port probe and
  the bind, just re-run; the race window is small and not worth engineering
  around for a demo harness.
