"""Mail conversation, read from the notification feed's local table (no Graph call).
Stage 2 replaces this with the adapter's own inbox discovery and drops the feed dependency."""
import sqlite3

from inbound import legacy
from inbound.core import Batch, Event, Unknown, matches

NAME, LANE, CADENCE = "mail", "local", 0
LABEL, SOURCE = "邮件", "outlook"


def claim(text):
    return [{"key": "mail:" + hit[5:], "root": hit[5:], "url": ""}
            for hit in dict.fromkeys(matches(r"\bmail:[A-Za-z0-9_+/=-]{16,512}", text))]


def read(ref, ctx):
    intake = legacy.borrow("intake")
    try:
        db = sqlite3.connect(intake.DB.absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
        try:
            health = (db.execute("SELECT health FROM progress WHERE source='mail'").fetchone() or ["never"])[0]
            top, = db.execute("SELECT coalesce(max(cursor), 0) FROM feed").fetchone()
            rows = db.execute("""SELECT cursor, occurred, sender, subject FROM feed
                                 WHERE service='mail' AND root=? AND cursor>? ORDER BY cursor""",
                              (ref["root"], ctx.cursor or 0)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        raise Unknown("feed-local-state") from None
    if health not in ("ok", "backlog", "time-budget"):
        raise Unknown(f"feed-{health}")
    return Batch([Event(id=c, subject=ref["key"], at=at, actor=sender or "?",
                        mine=(sender or "").split("@")[0] in ctx.aliases, text=f"subject: {subject or ''}")
                  for c, at, sender, subject in rows], cursor=top)
