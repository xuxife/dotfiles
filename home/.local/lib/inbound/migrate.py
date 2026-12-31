"""Import a source-watch database (sources, messages, bindings, sessions) into the inbound store.
Existing rows win (INSERT OR IGNORE), so running it again, or after inbound has started, changes nothing."""
import json
from pathlib import Path
import sqlite3

from inbound import core

ADAPTER = {"teams": "teams-thread", "chat": "teams-chat", "mail": "mail", "wi": "ado-wi"}


def migrate(db, path, dry=False):
    """Counts of rows added per table. The old file is opened read-only; dry=True rolls everything back."""
    old = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
    old.row_factory = sqlite3.Row
    count = dict.fromkeys(("subjects", "events", "bindings", "sessions"), 0)

    def put(table, sql, args):
        count[table] += db.execute(sql, args).rowcount

    try:
        for r in old.execute("SELECT * FROM sources"):
            ref = {k: r[k] for k in ("key", "team", "space", "root", "url")}
            ok = None if r["pos"] is None else r["ok"] or r["checked"] or r["added"]
            cadence = getattr(core.adapters().get(ADAPTER[r["kind"]]), "CADENCE", 0)
            # Keep the old schedule: a failing source waits for its retry, a good one for its interval.
            due = r["retry"] if r["error"] else (r["checked"] or 0) + cadence
            put("subjects", """INSERT OR IGNORE INTO subjects(key, adapter, ref, url, title, added, baseline, ok, cursor,
                               waiting, activity, checked, error, strikes, next_due, bark)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r["key"], ADAPTER[r["kind"]], json.dumps(ref), r["url"], r["title"], r["added"], r["since"], ok,
                 r["pos"], r["waiting"], r["activity"], r["checked"], r["error"], r["strikes"], due, r["bark"]))
        for m in old.execute("SELECT * FROM messages ORDER BY key, pos"):
            put("events", """INSERT OR IGNORE INTO events(subject, id, at, actor, mine, kind, attention, text, links, facts)
                             VALUES (?,?,?,?,?,?,?,?,'[]','{}')""",
                (m["key"], str(m["pos"]), m["at"], m["author"], m["mine"],
                 "mention" if m["mentioned"] else "message", "direct" if m["mentioned"] else "normal", m["text"]))
        for b in old.execute("SELECT * FROM bindings"):
            # `seen` was a message position; it becomes the log position of the last event at or before it.
            seen, = db.execute("SELECT coalesce(max(seq), 0) FROM events WHERE subject=? AND CAST(id AS INTEGER)<=?",
                               (b["key"], b["seen"])).fetchone()
            put("bindings", "INSERT OR IGNORE INTO bindings VALUES (?,?,?,?)", (b["key"], b["session"], b["prompted"], seen))
        for s in old.execute("SELECT * FROM sessions"):
            put("sessions", "INSERT OR IGNORE INTO sessions VALUES (?,?,?)", tuple(s))
    finally:
        old.close()
    db.rollback() if dry else db.commit()
    return count
