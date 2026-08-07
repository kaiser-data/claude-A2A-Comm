# Cross-vendor A2A conversation test — design

_Date: 2026-08-07 · Status: approved, not yet implemented_

## Problem

`claude-A2A-Comm` has 38 unit tests covering the protocol, store and hub in
isolation. Nothing proves the claim the project actually rests on: that a
**heterogeneous** set of coding agents — Claude Code, Codex, Cursor, Grok — can
hold a real conversation through the hub.

We want a runnable test that puts two real vendor CLIs on opposite ends of the
hub, has them exchange messages, and asserts afterwards that the messages
landed with correct provenance. Simple for two agents, extensible to more.

## Non-goals

- Autonomous, self-looping agents (agents deciding when to speak). Deferred;
  see "Follow-up" below.
- Running in GitHub Actions with real models. Live runs cost API tokens and
  require vendor auth, so they stay manual. The `--sim` path is CI-safe.
- Any change to `a2a_comm/`. The harness drives the shipped `bin/a2a` CLI only.

## Feasibility basis

All four CLIs are installed on the target machine and expose a one-shot
headless mode with shell access:

| Vendor | Invocation |
|---|---|
| Claude Code | `claude -p "<prompt>" --permission-mode bypassPermissions` |
| Codex | `codex exec --full-auto --skip-git-repo-check "<prompt>"` |
| Cursor | `cursor-agent -p "<prompt>" --force` |
| Grok | `grok -p "<prompt>" --permission-mode dontAsk` |

Exact permission flags are a best read of each CLI's `--help` and must be
confirmed against a live run during implementation.

## Architecture

A shell runner owns the conversation; vendor CLIs are pluggable adapters.

```
demo/
  a2a-talk.sh          # runner: preflight, orchestration, teardown
  lib/adapters.sh      # one function per vendor
  lib/briefing.md      # protocol briefing template rendered per agent
  verify.py            # reads hub state, asserts, exits 0/1
  README.md
```

The runner never touches hub internals — it uses the same `bin/a2a` commands a
human would, so the test exercises the real path.

## Run flow

1. **Preflight** — Python >= 3.10, every requested CLI on `PATH`, a free TCP
   port. Fail fast with a specific message naming what is missing.
2. **Isolate** — `A2A_COMM_HOME=$(mktemp -d)`; one scratch workdir per agent
   (`work/<name>`). Per-agent dirs are required: `.a2a-identity` is resolved
   from CWD, so this is what lets agents omit `--from`.
3. **Brief** — render `lib/briefing.md` into each workdir as **both**
   `AGENTS.md` and `CLAUDE.md`, personalised with that agent's name and its
   peer's. Codex, Cursor and Grok read `AGENTS.md` natively; Claude Code reads
   `CLAUDE.md`. One convention, no vendor-specific configuration.
4. **Register** — `a2a register <name>` per agent, run with cwd set to that
   agent's workdir.
5. **Converse** — alternate turns for `--turns N` (default 2 each = 4
   invocations). Each turn is one headless call instructing the agent to check
   its inbox and reply. stdout is captured to `logs/<n>-<name>.log`.
6. **Probe between turns** — after each turn, check the peer's inbox with
   `--peek --json`. If no new message arrived, record the turn as failed and
   continue, so a partial result is visible instead of a hang.
7. **Teardown** — `trap` on EXIT runs `a2a down` and removes the temp home
   (`--keep` retains it). Then print the transcript and run `verify.py`.

## Adapter table

`lib/adapters.sh` defines one function per vendor, invoked with cwd set to the
agent's workdir and the A2A environment exported:

```sh
adapter_claude() { claude -p "$PROMPT" --permission-mode bypassPermissions; }
adapter_codex()  { codex exec --full-auto --skip-git-repo-check "$PROMPT"; }
adapter_cursor() { cursor-agent -p "$PROMPT" --force; }
adapter_grok()   { grok -p "$PROMPT" --permission-mode dontAsk; }
adapter_sim()    { <read inbox, send canned reply>; }
```

Adding a vendor is one function plus one registry entry.

## Briefing content

The rendered `AGENTS.md` states, for its specific agent:

- the agent's own name and its peer's name
- that `a2a` is on `PATH` and the hub is already running — do not start one
- the command surface: `a2a inbox --json`, `a2a send <peer> "text"`,
  `a2a peers`, `a2a card <peer>`
- turn rules: send exactly one message per turn, keep it under three
  sentences, do not modify files outside this directory

The per-turn prompt stays short and points at the briefing file.

## Assertions (`verify.py`, stdlib only)

Reads `$A2A_COMM_HOME` after the run and asserts:

- both agents appear in `registry.json`
- each inbox holds at least the expected number of messages **and the sender
  is the other agent** — the claim that matters: a message written by a
  non-Claude process landed in a Claude agent's inbox with correct provenance
- every message is a well-formed A2A `Message` (role, `parts`, non-empty text)
- every message has a matching task file under `tasks/`

Exits non-zero with a readable report, so
`./demo/a2a-talk.sh claude codex && echo PASS` behaves like a test.

## Cost control and extensibility

- `--turns N` bounds spend; default is 4 total invocations.
- `--sim` swaps in a free fake peer that reads the inbox and sends a canned
  reply. Exercises the whole harness at zero cost and is safe for CI; it is
  how the runner gets debugged without burning tokens on each iteration.
- Per-turn timeout via a portable watchdog. macOS ships no `timeout(1)`, so
  coreutils must not be assumed.
- `./demo/a2a-talk.sh claude codex grok` — three or more agents round-robin
  with no change to the orchestration logic.
- `--task "<text>"` overrides the seed topic.

## Risks

The harness is deterministic; the agents are not. The first live run will
likely need briefing wording tweaks before a model reliably performs
"read inbox → send reply" rather than narrating what it would do. `--sim`
keeps that tuning cheap. Vendor permission flags may also need correction
against live behaviour.

## Follow-up (deliberately deferred)

Autonomous peers: launch each agent once, told to loop `a2a wait` → reason →
`a2a send` until a stop word. Genuinely agent-driven and the more convincing
demo, but headless CLIs are built for one-shot runs, making termination
unreliable and cost unbounded. Correct as a second step, once the transport is
proven by this design.
