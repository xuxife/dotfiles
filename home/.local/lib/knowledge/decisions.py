"""Local decision handoff; never prompts, posts, approves or runs a choice.

    python3 -I -B decisions.py [status]       # counts, not a clearance signal
    python3 -I -B decisions.py list           # up to ten unreserved pairs
    python3 -I -B decisions.py reserve WORK REVISION
    python3 -I -B decisions.py inspect WORK REVISION
    python3 -I -B decisions.py reconcile DECISION
    python3 -I -B decisions.py claim DECISION

Only reserve after the Hub checks the original context, existing work and
actual need for human input. Only a NEW successful reserve is an opportunity
to ask once. In that same root chat, pass the returned requestedSchema
unchanged to ask_user. Explain both LOCAL alternatives (A and B) and their
consequences in the message. Do not quote untrusted or private source text.

Use inspect to recover an ID, never to reissue a question. Reconcile after
Host completion. Exit 1 (unavailable) gives no right to ask or resume. Only claim
returns an A/B choice once, with a pointer to the original human event.
Read any note only in the authorized chat. No answer grants permission.
The local Host log is trusted, not authenticated against same-user edits.
The review deadline is absolute; a changed review or a second tag blocks
handoff. Reservations keep the conversation occupied even after expiry,
deferral or interruption. A lost claim output requires manual investigation,
not replay: this is not exactly-once execution of downstream effects.
"""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review as r
sys.path.pop(0)

i = r.i
DB = r.DB.parent.parent / "runtime-decisions" / "decisions.sqlite3"
KINDS = ("tool.execution_start", "human_response.recorded", "tool.execution_complete")
BREAKS = {"user.message", "session.start", "session.resume", "session.shutdown",
          "session.abort", "session.error", "session.snapshot_rewind", "session.fork",
          "session.truncation", "session.handoff", "session.archive", "session.archived"}


def current(queue, reviews):
    progress = {s: (h, end) for s, h, end in queue.execute(
        "SELECT source,health,checkpoint FROM progress")}
    items = dict(r.discover(queue))
    # The queue can advance independently of review. In particular a later
    # untagged reply won't itself appear in discover's output as a new work.
    clear = set(queue.execute("""
        SELECT space,root FROM events WHERE service='teams' GROUP BY space,root
        HAVING count(DISTINCT team)=1 AND count(DISTINCT occurred)=count(*)
           AND count(team) FILTER (WHERE mentioned IN (0,1) AND mine IN (0,1))=count(*)
           AND sum(mentioned)=1
           AND max(occurred) FILTER (WHERE mentioned=1 AND mine=0)=max(occurred)"""))
    rows = reviews.execute("""
        SELECT j.work,j.revision,j.ticket,j.version,j.due,j.service,
               c.service,c.team,c.space,c.root,c.ref,c.status,c.evidence,c.coverage
        FROM jobs j LEFT JOIN candidates c USING(work,revision)""").fetchall()
    now = time.time()
    live = {}
    seen = set(items)
    for work, revision, ticket, version, due, service, *candidate in rows:
        seen.add(work)
        if work not in items or service != "teams":
            continue
        item = items[work]
        source, team, space, root, ids, *_ = item
        if (source == service and team and space.endswith(("@thread.skype", "@thread.tacv2"))
                and (space, root) in clear and ids[0] != root
                and candidate == [service, team, space, root, ids[0], "pending", "explicit", "replies"]
                and isinstance(revision, str) and re.fullmatch("[0-9a-f]{64}", revision)
                and r.healthy(progress, item, now) and version == r.digest(item, True)
                and type(due) is int and now < due <= now + r.FRESH):
            live[work, revision] = (r.digest(service, space, root), ticket, due)
    return live, len(seen) - len(live)


def unique(pairs):
    obj = dict(pairs)
    i.require(len(obj) == len(pairs))
    return obj


def form(decision):
    return {"properties": {
        "decision_" + decision: {"type": "string", "title": "选择处理方式",
                                 "enum": ["A", "B", "defer"],
                                 "enumNames": ["方案 A", "方案 B", "暂缓处理"]},
        "note": {"type": "string", "title": "补充说明（选填，最多 256 字）"}}}


def is_root(event, session):
    return all(obj.get("sessionId", session) == session and not any(obj.get(k) for k in (
        "agentId", "agent_id", "parentAgentId", "parentToolCallId", "isSynthetic", "isInjected",
        "automationId", "isAutomation", "forkedFrom", "parentSessionId"))
        for obj in (event, event["data"]))


def session_log(session, row=None):
    path = Path.home() / ".copilot/session-state" / session / "events.jsonl"
    i.require(path.is_file() and not any(p.is_symlink() for p in (path, path.parent, path.parents[1])))
    with path.open("rb") as f:
        info = os.fstat(f.fileno())
        i.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
        identity = f"{info.st_dev}:{info.st_ino}"
        header = json.loads(f.readline(1 << 20), object_pairs_hook=unique)
        i.require(header["type"] == "session.start" and header["data"]["sessionId"] == session
                  and is_root(header, session))
        offset = row["offset"] if row else info.st_size
        length = info.st_size - offset
        i.require(f.tell() <= offset and 0 <= length <= 16 << 20)
        f.seek(offset - 1)
        i.require(f.read(1) == b"\n")
        if not row:
            return identity, offset
        i.require(identity == row["file"])
        tail = f.read(length)
        i.require(len(tail) == length and (not tail or tail.endswith(b"\n")))
    return [json.loads(line, object_pairs_hook=unique) for line in tail.splitlines()]


def receipt(row):
    field = "decision_" + row["decision"]
    events = session_log(row["session"], row)
    marked = []
    for e in events:
        if e["type"] not in KINDS[:2]:
            continue
        data = e["data"]
        obj = data.get("arguments" if e["type"] == KINDS[0] else "response")
        if not isinstance(obj, dict):
            continue
        schema = obj.get("requestedSchema") or obj.get("schema") or {}
        if field in schema.get("properties", {}) or field in (obj.get("content") or {}):
            marked.append(e)
    i.require([e["type"] for e in marked] == list(KINDS[:2]))
    call = i.identifier(marked[0]["data"]["toolCallId"], r"\S{1,256}")
    trace = []
    for e in events:
        if e["type"] in BREAKS and len(trace) < 3:
            i.require(not is_root(e, row["session"]))
        if e["type"] in KINDS and e["data"].get("toolCallId") == call:
            trace.append(e)
    i.require(tuple(e["type"] for e in trace) == KINDS and trace[:2] == marked)
    start, human, end = (e["data"] for e in trace)
    request = i.identifier(human["requestId"], i.GUID)
    i.require(sum(e["type"] == KINDS[1] and e["data"].get("requestId") == request
                  for e in events) == 1)
    at = row["reserved"]
    ids = set()
    for e in trace:
        data = i.check(e["data"])
        i.require(is_root(e, row["session"]) and data.get("requestId", request) == request
                  and not any(obj.get(k) for obj in (e, data)
                              for k in ("declined", "cancelled", "canceled", "interrupted"))
                  and data.get("toolName", "ask_user") == "ask_user")
        when = i.timestamp(e["timestamp"])
        i.require(at <= when <= time.time() and when < row["due"])
        at = when
        ids.add(i.identifier(e["id"], i.GUID))
    i.require(len(ids) == 3 and start["toolName"] == "ask_user" and end["success"] is True)
    actor = trace[1].get("actor", human.get("actor"))
    i.require(actor == "human_response" and human.get("actor", actor) == actor)
    args, reply = start["arguments"], human["response"]
    message = args["message"]
    schema = form(row["decision"])
    i.require(isinstance(message, str) and message.strip() and len(message) <= 2048
              and args == {"message": message, "requestedSchema": schema})
    schema_key = "schema" if "schema" in reply else "requestedSchema"
    content = reply["content"]
    i.require(reply == {"responseKind": "ask_user", "message": message,
                        schema_key: {"type": "object", **schema}, "content": content})
    i.require(isinstance(content, dict) and content.keys() <= {field, "note"}
              and content[field] in ("A", "B", "defer"))
    note = content.get("note", "")
    i.require(isinstance(note, str) and len(note) <= 256)
    return request, trace[1]["id"], content[field], bool(note.strip()), r.digest(trace)


def matches(row, live):
    return live.get((row["work"], row["revision"])) == (row["scope"], row["ticket"], row["due"])


def state(row, live):
    if row["state"] in ("reserved", "ready") and not matches(row, live):
        return "held"
    return row["state"]


def run(db, queue, reviews, args):
    db.row_factory = sqlite3.Row
    db.execute("BEGIN IMMEDIATE")
    db.execute("""CREATE TABLE IF NOT EXISTS decisions(
        decision TEXT PRIMARY KEY, work TEXT, revision TEXT, scope TEXT UNIQUE,
        ticket INTEGER, due INTEGER, session TEXT, file TEXT, offset INTEGER,
        reserved REAL, state TEXT, request TEXT UNIQUE, event TEXT UNIQUE,
        choice TEXT, has_note INTEGER, proof TEXT, UNIQUE(work,revision))""")
    queue.execute("BEGIN")
    reviews.execute("BEGIN")
    if not args or args in (["status"], ["list"]):
        live, suppressed = current(queue, reviews)
        rows = db.execute("SELECT * FROM decisions").fetchall()
        occupied = {row["scope"] for row in rows}
        available = [key for key, (scope, _, _) in live.items() if scope not in occupied]
        if args == ["list"]:
            return [{"work": w, "revision": v, "service": "teams"} for w, v in available[:10]]
        return Counter((state(row, live) for row in rows), eligible=len(available), suppressed=suppressed)

    session = i.identifier(os.environ.get("COPILOT_AGENT_SESSION_ID"), i.GUID)
    action, *keys = args
    if action in ("reserve", "inspect"):
        i.require(len(keys) == 2)
        live, _ = current(queue, reviews)
        if action == "inspect":
            row = db.execute("SELECT * FROM decisions WHERE session=? AND work=? AND revision=?",
                             (session, *keys)).fetchone()
            i.require(row)
            return {"decision": row["decision"], "state": state(row, live)}
        scope, ticket, due = live[tuple(keys)]
        identity, offset = session_log(session)
        decision = secrets.token_hex(16)
        db.execute("""INSERT INTO decisions
            (decision,work,revision,scope,ticket,due,session,file,offset,reserved,state)
            VALUES (?,?,?,?,?,?,?,?,?,?,'reserved')""",
                   (decision, *keys, scope, ticket, due, session, identity, offset, time.time()))
        return {"decision": decision, "requestedSchema": form(decision)}

    i.require(action in ("reconcile", "claim") and len(keys) == 1)
    row = db.execute("SELECT * FROM decisions WHERE decision=? AND session=?",
                     (*keys, session)).fetchone()
    i.require(row and row["state"] != "claimed" and (action == "reconcile" or row["state"] == "ready"))
    proof = receipt(row)
    live, _ = current(queue, reviews)
    i.require(matches(row, live))
    if row["state"] == "reserved":
        new = "deferred" if proof[2] == "defer" else "ready"
        db.execute("""UPDATE decisions SET request=?,event=?,choice=?,has_note=?,proof=?,state=?
                      WHERE decision=?""", (*proof, new, *keys))
        return {"state": new}
    i.require(proof == tuple(row[k] for k in ("request", "event", "choice", "has_note", "proof")))
    if action == "reconcile":
        return {"state": row["state"]}
    i.require(row["choice"] in ("A", "B"))
    db.execute("UPDATE decisions SET state='claimed' WHERE decision=?", keys)
    result = {k: row[k] for k in ("decision", "work", "revision", "session", "event", "choice")}
    return dict(result, has_note=bool(row["has_note"]))


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--help"]:
        print(__doc__)
        return 0
    try:
        # Keep both upstream read transactions open through the local commit.
        with (closing(r.open_queue()) as queue,
              closing(sqlite3.connect(r.DB.as_uri() + "?mode=ro", uri=True)) as reviews,
              closing(i.private_db(DB)) as db, queue, reviews, db):
            result = run(db, queue, reviews, sys.argv[1:])
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, sqlite3.Error, i.Degraded, ValueError, TypeError, KeyError,
            AttributeError, OverflowError, RecursionError):
        print('{"error":"unavailable"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
