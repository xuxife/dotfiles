#!/usr/bin/env bash
# Copilot userPromptSubmitted hook: route the prompt through the knowledge router
# and print {"additionalContext": ...}. Fails open: any error -> no output, exit 0.
state="${KL_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/knowledge-router}"
mkdir -p "$state" 2>/dev/null
router="$(dirname "$(readlink -f "$0")")/../../.local/lib/knowledge/router.py"
timeout 3 python3 "$router" hook 2>>"$state/hook.err" || true
exit 0
