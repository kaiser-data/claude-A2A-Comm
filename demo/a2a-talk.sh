#!/usr/bin/env bash
# a2a-talk.sh — drive a real conversation between coding agents over the
# A2A hub, then assert it actually happened.
#
#   ./demo/a2a-talk.sh claude codex
#   ./demo/a2a-talk.sh --sim                # free, no model calls
#   ./demo/a2a-talk.sh --turns 3 claude codex grok
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/adapters.sh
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
  --sim           shorthand for two free 'sim' agents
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
  "$@" &
  local pid=$!
  ( sleep "$secs"; kill -TERM "$pid" 2>/dev/null ) &
  local watchdog=$!
  local rc=0
  wait "$pid" || rc=$?
  kill -TERM "$watchdog" 2>/dev/null || true
  wait "$watchdog" 2>/dev/null || true
  return "$rc"
}

count_inbox() {  # count_inbox <agent> -> number of messages, without consuming
  a2a inbox "$1" --all --peek --json 2>/dev/null \
    | python3 -c 'import json,sys
raw = sys.stdin.read().strip()
print(len(json.loads(raw)) if raw else 0)' 2>/dev/null || echo 0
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
    export PROMPT
    export A2A_PEER="$peer"

    before_count="$(count_inbox "$peer")"

    echo "==> turn $turn_number: $name ($vendor) -> $peer"
    log="$LOGS/${turn_number}-${name}.log"
    if ! ( cd "$WORK/$name" \
           && A2A_NAME="$name" run_with_timeout "$TURN_TIMEOUT" "adapter_$vendor" \
         ) >"$log" 2>&1; then
      echo "    !! adapter exited non-zero or timed out (see $log)"
    fi

    after_count="$(count_inbox "$peer")"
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
