"""Offline reads of the inbound store with the notification feed's contract (`feed.py read` / `status`):
the same JSON shape, exit codes and `stale` field, over the events the feeds logged (`cls` set).
Never touches the network; SQLite opens with mode=ro. `cursor` is a strictly increasing arrival number
with gaps (resume with `--cursor <next_cursor>`); a late-indexed mail can arrive with an older time but
a newer cursor, so resume by cursor, not by time. Stale is not empty: check `stale` before concluding
that nothing happened. Mention rows carry ids only (sender "" and subject null, as in the feed)."""
import json
from pathlib import Path
import re
import sqlite3

from inbound import core, engine, store
from inbound.core import utc

FRESH = 900
DAY = 86400


def reader(path=None):
    path = path or store.state_dir() / "inbound.sqlite3"
    db = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("BEGIN")
    return db


def has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None


def status(db, now):
    names = core.FEEDS or ["mail", "teams-mentions"]
    rows = {r["key"]: r for r in db.execute("SELECT * FROM subs")} if has(db, "subs") else {}
    sources = {}
    for name in names:
        row = rows.get(name)
        at = row and engine.through(row)
        age = None if at is None else int(now - at)
        health = "never" if not row else row["error"] or ("ok" if row["ok"] is not None else "never")
        sources[name] = {"health": health, "through": at and utc(at), "age_seconds": age,
                         "fresh": health == "ok" and age is not None and 0 <= age <= FRESH}
        cursor = row and engine.decode(row["cursor"])
        if isinstance(cursor, dict) and "pending" in cursor:
            sources[name].update(pending=len(cursor["pending"]), lost=cursor.get("lost", 0))
    report = {"sources": sources, "fresh_seconds": FRESH, "cursor": 0, "rows": 0, "kinds_24h": {}, "backoff": None,
              "stale": [s for s in names if not sources[s]["fresh"]]}
    if has(db, "events"):
        report["rows"], = db.execute("SELECT count(*) FROM events WHERE cls IS NOT NULL").fetchone()
        if has(db, "sqlite_sequence"):
            report["cursor"] = (db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone() or [0])[0]
        report["kinds_24h"] = dict(db.execute("""SELECT cls, count(*) FROM events WHERE cls IS NOT NULL AND at>=?
                                                 GROUP BY cls ORDER BY cls""", (now - DAY,)))
    report["backoff"] = {name: {"strikes": r["strikes"], "until": utc(r["next_due"])}
                         for name, r in rows.items() if r["strikes"] and r["next_due"] > now} or None
    if has(db, "meta"):
        lanes = {n[5:]: json.loads(v) for n, v in db.execute("SELECT name, value FROM meta WHERE name LIKE 'lane:%'")}
        blocked = {k: {"strikes": v["strikes"], "until": utc(v["until"]), "reason": v.get("reason")}
                   for k, v in lanes.items() if v["until"] > now}
        if blocked:
            report["lanes"] = blocked
    return report


def row_item(row):
    cursor, subject, id, at, actor, text, facts, cls = row
    fields = json.loads(facts or "{}")
    fields.pop("class", None)
    item = {"cursor": cursor, "kind": cls, "time": utc(at), "sender": actor,
            "subject": text if subject.startswith("mail:") else None, "fields": fields}
    if subject.startswith("mail:"):
        return {**item, "service": "mail", "message_id": id, "conversation_id": subject[5:]}
    thread = re.fullmatch(r"teams:(19:[^:]+):(\d+)", subject)
    space, root = thread.groups() if thread else (subject[5:],) * 2
    return {**item, "service": "teams", "team_id": fields.get("team") or None, "space_id": space,
            "root_id": root, "message_id": id}


def read(db, now, kind=None, after=None, start=None, limit=50):
    report = status(db, now)
    result = {"items": [], "next_cursor": report["cursor"], "stale": report["stale"]}
    if not has(db, "events"):
        return result
    where, args = ["cls IS NOT NULL"], []
    if kind:
        where.append("cls=?")
        args.append(kind)
    if start is not None:
        where.append("at>=?")
        args.append(start)
    newest = after is None and start is None
    if after is not None:
        where.append("seq>?")
        args.append(after)
    rows = db.execute(f"""SELECT seq, subject, id, at, actor, text, facts, cls FROM events WHERE {' AND '.join(where)}
                          ORDER BY seq {'DESC' if newest else 'ASC'} LIMIT ?""", (*args, limit)).fetchall()
    if newest:
        rows.reverse()
    elif len(rows) == limit:
        # More may match; resume right after the last row returned.
        result["next_cursor"] = rows[-1][0]
    if after is not None:
        result["next_cursor"] = max(result["next_cursor"], after)
    result["items"] = [row_item(tuple(r)) for r in rows]
    return result


def text(result):
    lines = []
    for item in result["items"]:
        fields = " ".join(f"{k}={v}" for k, v in item["fields"].items() if v not in (None, False, "") and k != "title")
        who = item["sender"] or item.get("space_id", "")
        lines.append(f"{item['cursor']}\t{item['time']}\t{item['kind']}\t{who}\t{item['subject'] or ''}\t{fields}".rstrip())
    lines.append(f"next_cursor={result['next_cursor']}"
                 + (f" STALE={','.join(result['stale'])}" if result["stale"] else ""))
    return "\n".join(lines)
