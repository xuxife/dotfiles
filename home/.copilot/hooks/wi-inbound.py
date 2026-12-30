#!/usr/bin/env python3
"""userPromptSubmitted hook: bring ADO work-item news into a bound session.

A session is bound to a work item when a user message contains its URL
(`_workitems/edit/<id>`) or the session has written to it. On each prompt the
hook injects, for up to two bound items, the current status line and any
Discussion comments the session has not seen yet. It only reads a local cache;
when the cache is older than TTL it starts a detached refresh (`--refresh <id>`)
so the prompt never waits on ADO. The first injection per item shows the status
and the newest comment; later ones show only what changed.

It also runs source-watch (~/.local/lib/knowledge/sources.py) for the prompt:
Teams/WI links and `mail:<conversationId>` refs in it are registered as watched
sources of this session, the session's bound sources are marked active, and
their unseen new messages are injected once. Local SQLite only, no network.

Fails open: any error -> no output, exit 0. Subagents are skipped.
Set COPILOT_WI_INBOUND=off to disable both parts, SOURCE_WATCH=off for the second.
"""
import hashlib
import html
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "copilot-wi-inbound",
)
TTL = int(os.environ.get("COPILOT_WI_INBOUND_TTL", "600"))
MAX_ITEMS = 2
MAX_COMMENTS = 3
BIND_REF = re.compile(r"_workitems/edit/(\d{6,})", re.I)
ORG_URL = "https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/"
KNOWLEDGE = os.path.join(HERE, "..", "..", ".local", "lib", "knowledge")

_spec = importlib.util.spec_from_file_location("sync_gate", os.path.join(HERE, "sync-gate.py"))
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def bound_ids(prompt: str, events: list) -> list:
    """Most recently referenced first: the prompt, then the transcript backwards."""
    ids = []
    seq = [prompt]
    for ev in reversed(events):
        if ev.get("type") == "user.message":
            seq.append(str((ev.get("data") or {}).get("content", "")))
        elif ev.get("type") == "tool.execution_start":
            text = gate.tool_text(ev.get("data") or {})
            if gate.is_wit_write(text):
                seq.append(" ".join("_workitems/edit/" + w for w in re.findall(r"work[iI]tems/(\d{6,})", text)))
    for text in seq:
        for wid in reversed(BIND_REF.findall(text)):
            if wid not in ids:
                ids.append(wid)
    return ids[:MAX_ITEMS]


def plain(text: str, limit: int) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</li>|</div>", " ", text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def status_line(description: str) -> str:
    m = re.search(r"<p>\s*<b>\s*Status.*?</p>", description or "", re.I | re.S)
    return plain(m.group(0) if m else description, 300)


def render(wid: str, cache: dict, seen: dict) -> tuple:
    """Return (lines, new seen entry) for one work item."""
    status = cache.get("status", "")
    digest = hashlib.sha1(status.encode()).hexdigest()[:12]
    comments = cache.get("comments", [])
    first = not seen
    last_id = seen.get("comment", 0)
    fresh = [c for c in comments if c.get("id", 0) > last_id]
    if first:
        fresh = fresh[:1]
    lines = []
    if first or digest != seen.get("status"):
        lines.append(f"WI {wid} [{cache.get('state', '?')}] {cache.get('title', '')}: {status} ({ORG_URL}{wid})")
    for c in fresh[:MAX_COMMENTS]:
        lines.append(f"  new comment {c.get('date', '')[:16]} by {c.get('by', '?')}: {c.get('text', '')}")
    if len(fresh) > MAX_COMMENTS:
        lines.append(f"  ... and {len(fresh) - MAX_COMMENTS} more comments")
    if lines and not first and digest == seen.get("status"):
        lines.insert(0, f"WI {wid} [{cache.get('state', '?')}] {cache.get('title', '')}")
    top = max([c.get("id", 0) for c in comments] + [last_id])
    return lines, {"status": digest, "comment": top}


def read_json(path: str, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def cache_path(wid: str) -> str:
    return os.path.join(STATE_DIR, "cache", f"{wid}.json")


def spawn_refresh(wid: str) -> None:
    lock = os.path.join(STATE_DIR, "cache", f"{wid}.lock")
    try:
        if time.time() - os.path.getmtime(lock) < 120:
            return
    except OSError:
        pass
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    open(lock, "w").close()
    subprocess.Popen(
        [sys.executable, os.path.realpath(__file__), "--refresh", wid],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=open(os.path.join(STATE_DIR, "refresh.err"), "a"), start_new_session=True,
    )


def amcp(action: dict) -> dict:
    exe = shutil.which("amcp") or os.path.expanduser("~/.local/bin/amcp")
    out = subprocess.run(
        [exe, "call", "ado", "wit_work_item", json.dumps(action), "--", "--org", "msazure"],
        capture_output=True, text=True, timeout=90, check=True,
    ).stdout
    return json.loads(json.loads(out)["content"][0]["text"])


def refresh(wid: str) -> None:
    item = amcp({"action": "get", "project": "CloudNativeCompute", "id": int(wid),
                 "fields": ["System.Title", "System.State", "System.Description"]})
    fields = item.get("fields", {})
    com = amcp({"action": "get_comments", "project": "CloudNativeCompute", "workItemId": int(wid), "top": 10})
    write_json(cache_path(wid), {
        "fetched_at": time.time(),
        "title": plain(fields.get("System.Title", ""), 120),
        "state": fields.get("System.State", ""),
        "status": status_line(fields.get("System.Description", "")),
        "comments": [
            {"id": c.get("id", 0), "date": c.get("createdDate", ""),
             "by": (c.get("createdBy") or {}).get("displayName", "?"), "text": plain(c.get("text", ""), 400)}
            for c in com.get("comments", [])
        ],
    })


def work_items(session: str, prompt: str, payload: dict) -> tuple:
    path = payload.get("transcriptPath") or payload.get("transcript_path") or os.path.expanduser(
        f"~/.copilot/session-state/{session}/events.jsonl")
    events = gate.load_events(path) if os.path.exists(path) else []
    ids = bound_ids(prompt, events)
    if not ids:
        return ids, []
    seen_file = os.path.join(STATE_DIR, "sessions", f"{session}.json")
    seen = read_json(seen_file, {})
    out = []
    for wid in ids:
        cache = read_json(cache_path(wid), None)
        if not cache or time.time() - cache.get("fetched_at", 0) > TTL:
            spawn_refresh(wid)
        if cache:
            lines, seen[wid] = render(wid, cache, seen.get(wid, {}))
            out += lines
    write_json(seen_file, seen)
    if not out:
        return ids, []
    header = ("Bound ADO work item update (auto-injected; Description = current status, Discussion = history). "
              "Take teammates' new comments into account. Write to it only for its own scope: "
              "user decisions, blockers and outcomes; no routine progress, no unrelated work.")
    return ids, [header] + out


def watched(session: str, prompt: str, ids: list) -> list:
    """source-watch: register links in the prompt, inject unseen news (WIs shown above are skipped)."""
    sys.path.insert(0, os.path.realpath(KNOWLEDGE))
    try:
        import sources
    finally:
        sys.path.pop(0)
    lines = sources.on_prompt(session, prompt, skip=set(ids))
    return [sources.HEADER] + lines if lines else []


def main() -> None:
    if os.environ.get("COPILOT_WI_INBOUND", "on") == "off":
        return
    payload = json.loads(sys.stdin.read() or "{}")
    if payload.get("parentAgentId") or payload.get("parent_agent_id"):
        return
    session = payload.get("sessionId") or payload.get("session_id")
    if not session:
        return
    prompt = str(payload.get("prompt") or "")
    ids, blocks = [], []
    try:
        ids, out = work_items(session, prompt, payload)
        blocks.append(out)
    except Exception:
        pass
    try:
        blocks.append(watched(session, prompt, ids))
    except Exception:
        pass
    text = "\n\n".join("\n".join(b) for b in blocks if b)
    if text:
        print(json.dumps({"additionalContext": text}, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--refresh":
        try:
            refresh(sys.argv[2])
        finally:
            try:
                os.remove(os.path.join(STATE_DIR, "cache", f"{sys.argv[2]}.lock"))
            except OSError:
                pass
        sys.exit(0)
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
