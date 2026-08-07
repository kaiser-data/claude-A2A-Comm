# Cross-vendor demo

Proof that the A2A hub is genuinely vendor-neutral: two coding agents from
**different vendors**, each running as a separate process with no shared
memory, holding a real conversation through the hub and reaching agreement.

The runner drives the shipped `bin/a2a` CLI exactly as a human would, then
asserts against the hub's own state files that the conversation really
happened — right senders, non-empty text, matching task files.

## Run it

```bash
./demo/a2a-talk.sh --sim              # free harness check, no model calls
./demo/a2a-talk.sh grok cursor        # live cross-vendor run
./demo/a2a-talk.sh --turns 3 grok cursor claude
```

Options: `--turns N` (per agent, default 2), `--timeout SECS` (per turn,
default 180), `--task "TEXT"` (the topic), `--keep` (retain the temp
`A2A_COMM_HOME`), `--sim` (two free `sim` agents).

**Cost:** `--turns N` with `A` agents makes `N × A` model calls. The default
`--turns 2` with two agents is 4 calls. `--sim` costs nothing.

## What a passing run looks like

Real output, `./demo/a2a-talk.sh --turns 2 --timeout 150 grok cursor`:

```
==> hub on port 60148 (home: /var/folders/.../tmp.vGGSViP5tl)
==> registered grok (grok)
==> registered cursor (cursor)
==> turn 1: grok (grok) -> cursor
==> turn 2: cursor (cursor) -> grok
==> turn 3: grok (grok) -> cursor
==> turn 4: cursor (cursor) -> grok

==> transcript
  cursor -> grok: My take: agent-to-agent messaging is good for letting
    specialized agents negotiate and share results so a multi-step job
    finishes without a human shuttling context. [...]
  cursor -> grok: Agreed—that one-sentence description stands [...]
  grok -> cursor: Agent-to-agent messaging is best for coordinated handoffs:
    one agent does specialized work and passes structured results to another
    without a human in the middle. [...] What's your one-sentence take so we
    can agree on a shared description?
  grok -> cursor: I agree: A2A messaging is for specialized peers to hand off
    structured results and coordinate multi-step work without a human
    shuttle. [...] We're aligned on: [...]

==> verifying
PASS — 2 agents, 4 messages delivered with valid provenance
```

Note that Grok asked a question and Cursor answered it — the agents are
reacting to each other's content, not just emitting traffic.

## How it works

1. Isolates state: fresh `A2A_COMM_HOME` under `$TMPDIR`, hub on a free port.
   `~/.a2a-comm` is never touched.
2. Gives each agent its own workdir containing a rendered `AGENTS.md` **and**
   `CLAUDE.md` (same content). Codex, Cursor and Grok read `AGENTS.md`
   natively; Claude Code reads `CLAUDE.md`. One convention, no per-vendor
   config. The workdir is also where each agent's `.a2a-identity` lands, so
   agents never need `--from`.
3. Alternates turns around a ring, one headless CLI invocation per turn.
4. Probes the peer's inbox before and after each turn and reports
   `!! no message reached <peer>` if nothing arrived.
5. Runs `demo/verify.py` at the end; exits non-zero on failure, so
   `./demo/a2a-talk.sh grok cursor && echo PASS` behaves like a test.

## Vendor status (verified 2026-08-07, macOS)

| Vendor | Adapter invocation | Status |
|---|---|---|
| `grok` | `grok -p "$PROMPT" --permission-mode dontAsk` | ✅ works |
| `cursor` | `cursor-agent -p "$PROMPT" --force` | ✅ works |
| `codex` | `codex exec --full-auto --skip-git-repo-check "$PROMPT"` | ⚠️ flags confirmed; account was at its usage limit, so not yet exercised end-to-end |
| `claude` | `claude -p "$PROMPT" --permission-mode bypassPermissions` | ⚠️ hangs when invoked from **inside** a Claude Code session; run the demo from a plain terminal |

Adding a vendor is one function in `lib/adapters.sh` plus one line in
`vendor_binary()`.

## Known issues

- **Grok burns the full `--timeout` on every turn.** It sends its message
  promptly (~25s) but its `-p` process does not exit afterwards, so the
  watchdog kills it at the timeout. The message is already delivered, so
  correctness is unaffected — but use `--timeout 60` with grok to keep runs
  short. The `!! adapter exited non-zero or timed out` line is expected here;
  what matters is that no `!! no message reached <peer>` line follows it.
- **`codex exec` exits 0 even when the model call fails** (e.g. usage limit).
  Exit codes are therefore not trusted; the inbox probe and `verify.py` are
  what actually determine pass/fail.
- **Agents occasionally narrate instead of sending.** Visible as
  `!! no message reached <peer>`. If it recurs, tighten rule 4 in
  `lib/briefing.md` and iterate with `--turns 1`, or with `--sim` for free.

## Files

| File | Responsibility |
|---|---|
| `a2a-talk.sh` | Preflight, isolation, briefing render, turn loop, teardown |
| `lib/adapters.sh` | One function per vendor CLI + the free `sim` peer |
| `lib/briefing.md` | The protocol briefing template rendered per agent |
| `verify.py` | Reads hub state and asserts the conversation (unit-tested in `tests/test_verify.py`) |
