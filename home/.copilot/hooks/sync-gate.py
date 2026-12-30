#!/usr/bin/env python3
"""agentStop hook: nudge a session to sync its ADO work item after a milestone.

When the turn that just ended created or completed a pull request and made no
ADO work-item write, return {"decision": "block", "reason": ...} once, so the
agent takes one more turn to update the work item. Everything else passes.

Fails open: any error -> no output, exit 0. Subagents and forced continuations
are never blocked. Each milestone tool call is enforced at most once.
Set COPILOT_SYNC_GATE=shadow to log decisions without blocking, or =off.
"""
import json
import os
import re
import sys
import time

STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "copilot-sync-gate",
)

PR_CREATE = re.compile(r"az repos pr create|repo_create_pull_request|gh pr create")
PR_COMPLETE = re.compile(
    r"az repos pr update[^\n]*--status\s+(completed|abandoned)|gh pr merge|"
    r"repo_update_pull_request[^\n]*\"status\"\s*:\s*\"(completed|abandoned)"
)
ADO_PR = re.compile(r"az repos pr|repo_(create|update)_pull_request|dev\.azure\.com|visualstudio\.com")
WIT_WRITE = re.compile(
    r"az boards work-item (update|create|relation add)|"
    r"wit_(update_work_item|add_work_item_comment|link_work_item_to_pull_request|"
    r"work_items_link|create_work_item|update_work_items_batch)|"
    r"az repos pr (create|update)[^\n]*--work-items"
)
WIT_URL = re.compile(r"_apis/wit/work[iI]tems", re.I)
HTTP_WRITE = re.compile(
    r"-X\s*(POST|PATCH)|--request\s+(POST|PATCH)|json-patch|requests\.(post|patch)|"
    r"method\s*=\s*['\"](POST|PATCH)|--data|\s-d\s|urllib\.request\.Request\([^)]*data="
)
WORKITEM_REF = re.compile(
    r"_workitems/edit/(\d{6,})|\b(?:Task|Bug|User Story|Feature|Epic|work item|WI)\s*#?(\d{6,})", re.I
)


def is_wit_write(text: str) -> bool:
    if WIT_WRITE.search(text):
        return True
    return bool(WIT_URL.search(text) and HTTP_WRITE.search(text))


def tool_text(data: dict) -> str:
    args = data.get("arguments")
    if not isinstance(args, str):
        args = json.dumps(args, ensure_ascii=False)
    return f"{data.get('toolName', '')} {args}"


def load_events(path: str) -> list:
    events = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def work_item_ids(events: list) -> list:
    ids = []
    for ev in events:
        found = []
        if ev.get("type") == "user.message":
            text = str((ev.get("data") or {}).get("content", ""))
            found = [m.group(1) or m.group(2) for m in WORKITEM_REF.finditer(text)]
        elif ev.get("type") == "tool.execution_start":
            text = tool_text(ev.get("data") or {})
            if is_wit_write(text):
                found = re.findall(r"work[iI]tems/(\d{6,})", text)
                found += re.findall(r"--id\s+(\d{6,})", text)
        for wid in found:
            if wid not in ids:
                ids.append(wid)
    return ids


def decide(payload: dict, events: list, enforced: set) -> tuple:
    """Return (reason or None, milestone tool-call ids, info dict)."""
    last_user = max((i for i, e in enumerate(events) if e.get("type") == "user.message"), default=-1)
    turn = events[last_user + 1:]
    milestones, wit_written, ado_pr = [], False, False
    for ev in turn:
        if ev.get("type") != "tool.execution_start":
            continue
        data = ev.get("data") or {}
        text = tool_text(data)
        if is_wit_write(text):
            wit_written = True
        kind = "created" if PR_CREATE.search(text) else "completed" if PR_COMPLETE.search(text) else None
        if kind:
            call_id = data.get("toolCallId") or f"{kind}:{len(milestones)}"
            if call_id not in enforced:
                milestones.append((call_id, kind))
            ado_pr = ado_pr or bool(ADO_PR.search(text))
    info = {"milestones": [k for _, k in milestones], "wit_written": wit_written, "ado_pr": ado_pr}
    if not milestones or wit_written:
        return None, [c for c, _ in milestones], info
    ids = list(reversed(work_item_ids(events)))
    info["work_items"] = ids[:5]
    if not ids:
        # No bound work item: log only; quick fixes often have none by design.
        return None, [c for c, _ in milestones], info
    kinds = " and ".join(sorted({k for _, k in milestones}))
    target = ", ".join(ids[:3])
    reason = (
        f"Sync gate: this turn {kinds} a pull request but did not update ADO work item {target}. "
        "If the PR implements that work item, link it and refresh the Description's current state; "
        "add a Discussion comment only for a user decision, blocker or outcome, not routine progress. "
        "If the PR is outside the item's scope, do not write to it; say so in one line instead."
    )
    return reason, [c for c, _ in milestones], info


def main() -> None:
    mode = os.environ.get("COPILOT_SYNC_GATE", "enforce")
    if mode == "off":
        return
    payload = json.loads(sys.stdin.read() or "{}")
    if payload.get("parentAgentId") or payload.get("parent_agent_id"):
        return
    if payload.get("stop_hook_active") or payload.get("stopHookActive"):
        return
    path = payload.get("transcriptPath") or payload.get("transcript_path")
    session = payload.get("sessionId") or payload.get("session_id") or "unknown"
    if not path or not os.path.exists(path):
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    state_file = os.path.join(STATE_DIR, f"{session}.json")
    try:
        enforced = set(json.load(open(state_file)))
    except (OSError, ValueError):
        enforced = set()
    reason, call_ids, info = decide(payload, load_events(path), enforced)
    if call_ids:
        with open(state_file, "w") as fh:
            json.dump(sorted(enforced | set(call_ids)), fh)
    with open(os.path.join(STATE_DIR, "decisions.jsonl"), "a") as fh:
        fh.write(json.dumps({
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "session": session, "mode": mode, "block": bool(reason), **info,
        }) + "\n")
    if reason and mode == "enforce":
        print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
