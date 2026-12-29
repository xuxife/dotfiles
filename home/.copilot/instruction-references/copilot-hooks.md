---
keywords: [Copilot command hooks, Copilot CLI hooks, Agent Host hooks, sessionStart, userPromptSubmitted, additionalContext, hookSpecificOutput, preToolUse, permissionDecision, agentStop, task_complete, hook.start, completion receipt, Hook 回执, 上下文注入]
last_verified: 2026-12-23
sources: [session 7e47b26b-b453-41d9-b3d4-8b03f0f33204, session fdd8b037-2b67-4f99-b1c5-3d43a26e540c, dotfiles 0008661 and 61c8724, ~/hub/state/tasks.md personal-agent-runtime]
freshness_days: 60
---

# Copilot command hooks: CLI and Agent Host

Check the actual host in a fresh session. A command that works on stdin or
an entry in `~/.copilot/settings.json` is not proof of host delivery. Keep
probe data synthetic and diagnostics off stdout.

## Context injection

For `sessionStart` and `userPromptSubmitted`, emit one JSON object with
top-level `additionalContext`, e.g. `{"additionalContext":"probe-01"}`.
The tested versions ignored Claude-style `hookSpecificOutput`. Check for the
probe in the transformed prompt **before** the assistant responds, not in
the user input. Test the rendered brief, not just its ranking.

## Tool decisions

The tested Agent Host delivered `toolName` and `toolArgs` to `preToolUse`,
including `toolArgs.url` for the integrated browser. A refusal returns
`{"permissionDecision":"deny","permissionDecisionReason":"reason"}`.
Test with a harmless fixture and verify that the tool did not run and the
reason was visible. A crashing hook can also block a tool; distinguish a
command error from a policy denial. See `home/.copilot/hooks/browser-guard.py`.

## Stop receipts

Noninteractive CLI turns can finish with `task_complete` instead of final
prose. The event log can lag `agentStop` by more than 100 ms. In
`home/.local/lib/knowledge/continuity.py`, `_stop_offset` waits briefly for
the `hook.start` marker matching **both** the session and stop timestamp.
Read only the root turn before that marker. For a terminal tool call,
`_turn` requires one `task_complete` and a successful `tool.execution_complete`
with matching `toolCallId` and `interactionId`. Neither its arguments nor its
result are report text. A missing marker or mismatched receipt is not evidence
of completion; never substitute the last visible answer.

## Recheck after changes

Run `python3 -m unittest discover -s home/.local/lib/knowledge/tests -p test_continuity.py`
in dotfiles. Then use two clean CLI sessions with the same isolated working
directory: make a supported choice, end the process, and verify its source
and event on the next prompt. Repeat with a changed choice and an ambiguous
continuation. The five-session CLI check on 2026-12-23 covered these cases
only. Independently start a new Agent Host chat after registering a hook;
check injection, denial and stop evidence separately. The Host picked up
new hooks in fresh chats without a restart in the December tests; that did
not verify CLI/Host parity or cross-device handoff.
