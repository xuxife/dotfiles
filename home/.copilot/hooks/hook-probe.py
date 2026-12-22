#!/usr/bin/env python3
"""Log-only Copilot hook probe.

Records which lifecycle events fire and the shape of their payloads, without
prompt or response text, to ~/.local/state/copilot-hook-probe/events.jsonl.
Never blocks: always prints nothing and exits 0.
"""
import json
import os
import sys
import time

SAFE_SCALARS = {
    "sessionId", "session_id", "agentId", "agent_id", "agentName", "agent_name",
    "agentType", "agent_type", "parentAgentId", "parent_agent_id", "cwd",
    "source", "reason", "stopReason", "stop_reason", "stopHookActive",
    "stop_hook_active", "notificationType", "notification_type", "trigger",
    "toolName", "tool_name", "hook_event_name", "timestamp",
}


def main() -> None:
    event = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        payload = {}
    record = {
        "logged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,
        "keys": sorted(payload.keys()) if isinstance(payload, dict) else [],
    }
    if isinstance(payload, dict):
        for key in SAFE_SCALARS & payload.keys():
            value = payload[key]
            if isinstance(value, (str, int, float, bool)) or value is None:
                record[key] = value
        for key in ("transcriptPath", "transcript_path"):
            if key in payload:
                record["has_transcript"] = bool(payload[key])
    state = os.path.join(
        os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
        "copilot-hook-probe",
    )
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, "events.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
