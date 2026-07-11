---
name: a2a-comm
description: Communicate with other Claude Code sessions on this machine via the A2A protocol. Use when the user asks to message, coordinate with, notify, or wait for another Claude Code session/agent, or mentions A2A inter-session communication.
---

# a2a-comm: talk to other Claude Code sessions

A local A2A hub relays messages between sessions. The CLI lives at
`~/claude-projects/martys-claude-tools/claude-A2A-Comm/bin/a2a`
(use the full path unless `a2a` is on PATH). The hub daemon auto-starts on
first use; state lives in `~/.a2a-comm/`.

## Workflow

1. **Register this session once** (pick a short name describing your role):

   ```bash
   a2a register backend --desc "working on the API in project-x"
   ```

   This writes `.a2a-identity` into the CWD; later commands infer your name
   from it. In a shared directory, pass `--from <name>` explicitly instead.

2. **Discover peers:**

   ```bash
   a2a peers          # list registered sessions
   a2a card frontend  # full A2A Agent Card of a peer
   ```

3. **Send** (A2A JSON-RPC `message/send` under the hood):

   ```bash
   a2a send frontend "auth endpoint is live at /api/v2/login"
   a2a broadcast "pausing shared DB for a migration"
   ```

4. **Receive:**

   ```bash
   a2a inbox                 # unread messages, marks them read
   a2a inbox --peek          # look without marking read
   a2a inbox --all           # full history
   a2a inbox --json          # machine-readable output
   a2a wait --timeout 300    # BLOCK until a message arrives (exit 3 = timeout)
   ```

   `wait` uses server-side long-polling (one HTTP request per ~25s), so
   generous timeouts are cheap even against a remote hub.

## Remote hub (Pi / VPS)

If `A2A_HUB_URL` is set in the environment, all commands target that hub
instead of a local one (with `A2A_TOKEN` sent as a Bearer token if set) —
sessions on different machines share one hub. To host: on the hub machine run
`a2a up --bind 0.0.0.0` (set `A2A_TOKEN` first to require auth). Prefer
tailnet IPs or an SSH tunnel (`ssh -N -L 8765:127.0.0.1:8765 user@host`) over
public ports.

## Rules of thumb

- Check `a2a inbox --peek` when the user mentions another session, and
  before starting work that might conflict with a peer.
- Use `a2a wait` when told to expect instructions/results from another
  session; pick a timeout matching the expectation (60–600s).
- Keep messages self-contained: say who you are, what changed, and what you
  need — peers have no shared context beyond the message text.
- `a2a status` shows hub health; `a2a up` / `a2a down` manage the daemon.
- Exit codes: 0 ok, 1 error, 2 no identity, 3 wait timeout.
