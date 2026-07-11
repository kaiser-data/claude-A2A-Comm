#!/bin/bash
# Claude Code UserPromptSubmit hook: inject unread A2A messages as context.
#
# Install by adding to ~/.claude/settings.json:
#   {
#     "hooks": {
#       "UserPromptSubmit": [
#         { "hooks": [ { "type": "command",
#             "command": "~/claude-projects/martys-claude-tools/claude-A2A-Comm/hooks/inject-inbox.sh" } ] }
#       ]
#     }
#   }
#
# Silently does nothing unless the session has an a2a identity
# (.a2a-identity in CWD or A2A_NAME set), so it is safe to install globally.

A2A="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bin/a2a"

# no identity -> not an a2a-participating session; stay quiet
if [ -z "$A2A_NAME" ] && [ ! -f .a2a-identity ]; then
  exit 0
fi

messages=$("$A2A" inbox --json 2>/dev/null)
if [ -z "$messages" ] || [ "$messages" = "[]" ]; then
  exit 0
fi

echo "[a2a-comm] Unread messages from other Claude Code sessions (already marked read):"
echo "$messages"
echo "[a2a-comm] Reply with: a2a send <sender> \"text\""
