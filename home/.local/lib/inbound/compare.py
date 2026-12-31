"""Shadow check for cutover: does `inbound read` show what `feed.py read` shows over one window?
Compares a copy of the old feed (events.sqlite3, read-only) with the inbound store, per service, by message
id: same kind, subject, fields and, for mentions, the same team/space/root. Sender is ignored (mention rows
carry none and mail keeps only a lowercase address). The window for a service ends where either side had
read to, so a scan that is merely behind is not blamed."""
import json
from pathlib import Path
import sqlite3
import time

from inbound import engine, readapi
from inbound.core import Event, utc

EXAMPLES = 3
SERVICES = (("mail", "mail"), ("teams", "teams-mentions"))


def key(item):
    if item["service"] == "mail":
        return ("mail", item["message_id"])
    return ("teams", item["space_id"], item["message_id"])


def old_items(path, start, end):
    old = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=15)
    try:
        items = []
        for service, team, space, root, ref, occurred, kind, subject, fields in old.execute(
                """SELECT service, team, space, root, ref, occurred, kind, subject, fields FROM feed
                   WHERE occurred>=? AND occurred<? ORDER BY cursor""", (start, end)):
            item = {"service": service, "kind": kind, "fields": json.loads(fields or "{}"), "message_id": ref, "at": occurred}
            if service == "mail":
                item["subject"] = Event("x", "x", 0, "", False, text=subject or "").text  # the log keeps 300 characters
            else:
                item.update(space_id=space, root_id=root, team_id=team or None)
            items.append(item)
        progress = dict(old.execute("SELECT source, checkpoint FROM progress"))
    finally:
        old.close()
    return items, progress


def new_items(db, start, end):
    rows = db.execute("""SELECT seq, subject, id, at, actor, text, facts, cls FROM events
                         WHERE cls IS NOT NULL AND at>=? AND at<? ORDER BY seq""", (start, end)).fetchall()
    return [{**readapi.row_item(tuple(r)), "at": r["at"]} for r in rows]


def shape(item):
    keep = ("kind", "fields", "subject") if item["service"] == "mail" else ("kind", "fields", "team_id", "space_id", "root_id")
    return {k: item.get(k) for k in keep}


def brief(item):
    return {k: v[:60] if isinstance(v, str) else v for k, v in shape(item).items()} | {"id": item["message_id"][:40]}


def compare(db, feed_path, window=None, now=None):
    """Counts per service of matched, only_old, only_new and different rows, with a few redacted examples."""
    now = now or time.time()
    start, end = window or (now - readapi.DAY, now)
    old, progress = old_items(feed_path, start, end)
    new = new_items(db, start, end)
    subs = {r["key"]: r for r in db.execute("SELECT * FROM subs")} if readapi.has(db, "subs") else {}
    report = {"window": [utc(start), utc(end)], "services": {}, "ok": True}
    for service, source in SERVICES:
        reached = [progress.get(source), engine.through(subs[source]) if source in subs else None]
        limit = min([end] + [x for x in reached if x is not None])
        mine = {key(i): i for i in new if i["service"] == service and i["at"] < limit}
        theirs = {key(i): i for i in old if i["service"] == service and i["at"] < limit}
        both = mine.keys() & theirs.keys()
        different = sorted((k for k in both if shape(mine[k]) != shape(theirs[k])), key=str)
        only_old, only_new = sorted(theirs.keys() - mine.keys(), key=str), sorted(mine.keys() - theirs.keys(), key=str)
        report["services"][service] = {
            "through": utc(limit), "old": len(theirs), "new": len(mine), "matched": len(both) - len(different),
            "only_old": len(only_old), "only_new": len(only_new), "different": len(different),
            "examples": {"only_old": [brief(theirs[k]) for k in only_old[:EXAMPLES]],
                         "only_new": [brief(mine[k]) for k in only_new[:EXAMPLES]],
                         "different": [{"old": brief(theirs[k]), "new": brief(mine[k])} for k in different[:EXAMPLES]]}}
        report["ok"] &= not (only_old or only_new or different)
    return report
