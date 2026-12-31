"""Import the old stores into the inbound store: a source-watch database (sources, messages, bindings,
sessions) and the notification feed (mail and mention rows, plus where each scan had read to).
Existing rows win (INSERT OR IGNORE), so running it again, or after inbound has started, changes nothing."""
import json
from pathlib import Path
import sqlite3

from inbound import core
from inbound.adapters import mail
from inbound.core import Event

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
        # The mail feed re-reads the last quarter hour: what was already announced must not look new.
        db.execute("""UPDATE subjects SET baseline=max(baseline, coalesce((SELECT max(at) FROM events
                      WHERE events.subject=subjects.key), 0)) WHERE adapter='mail'""")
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


def from_feed(db, path, dry=False):
    """Import the feed's 14 days of mail and mention rows, keeping each old cursor number as the event's `seq`
    (a reader resuming with the old next_cursor loses nothing) and seeding the two feeds' resume points from
    its progress table. A row whose seq is taken is added under a new number; a known row is skipped."""
    old = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
    count = {"events": 0, "subs": 0}
    try:
        for cursor, service, team, space, root, ref, occurred, sender, kind, subject, fields in old.execute(
                "SELECT cursor, service, team, space, root, ref, occurred, sender, kind, subject, fields FROM feed ORDER BY cursor"):
            fields = json.loads(fields or "{}")
            if service == "mail":
                event = Event(ref, "mail:" + root, occurred, sender or "", False, "message", mail.attention(kind, fields),
                              subject or "", facts={"class": kind, **fields})
            else:
                event = Event(ref, f"teams:{space}:{root}" if team else f"chat:{space}", occurred, "", False,
                              "mention", "direct", "", facts={"class": kind, **fields})
            if db.execute("SELECT 1 FROM events WHERE subject=? AND id=?", (event.subject, event.id)).fetchone():
                continue
            taken = db.execute("SELECT 1 FROM events WHERE seq=?", (cursor,)).fetchone()
            count["events"] += db.execute(
                """INSERT INTO events(seq, subject, id, at, actor, mine, kind, attention, text, links, facts, cls)
                   VALUES (?,?,?,?,?,?,?,?,?,'[]',?,?)""",
                (None if taken else cursor, event.subject, event.id, event.at, event.actor, event.mine, event.kind,
                 event.attention, event.text, json.dumps(event.facts), kind)).rowcount
        for source, checkpoint in old.execute("SELECT source, checkpoint FROM progress WHERE checkpoint IS NOT NULL"):
            if source in ("mail", "teams-mentions"):
                db.execute("INSERT OR IGNORE INTO subs(key, added) VALUES (?, ?)", (source, checkpoint))
                count["subs"] += db.execute("UPDATE subs SET cursor=? WHERE key=? AND cursor IS NULL",
                                            (json.dumps({"through": checkpoint}), source)).rowcount
    finally:
        old.close()
    db.rollback() if dry else db.commit()
    return count
