#!/usr/bin/env bash
# Adapter table: one function per vendor CLI.
#
# Contract: each adapter is called with cwd set to the agent's workdir and
# reads $PROMPT (the turn instruction), $A2A_NAME and $A2A_PEER from the
# environment. It must run one headless turn and exit.
#
# Adding a vendor = add a function here + a line in vendor_binary().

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
  local incoming count
  incoming="$(a2a inbox --json 2>/dev/null || echo '[]')"
  count="$(printf '%s' "$incoming" \
    | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))' 2>/dev/null \
    || echo 0)"
  echo "sim[$A2A_NAME] read $count message(s)"
  a2a send "$A2A_PEER" "sim reply from $A2A_NAME after reading $count message(s)"
}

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
