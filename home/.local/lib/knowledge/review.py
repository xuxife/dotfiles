"""Run `python3 -I -B review.py` manually. Aggregate counts only; no delivery.

The separate private review database holds immutable candidates keyed by
(work, revision). Only the matching pair in jobs is current. A NULL revision
means unexamined or failed, not cleared. Recheck intake health and freshness
before any future use. Even pending means an observed ask, not authorization
or proof it remains open outside the available context.

Each run reconciles the local append-only queue, then examines at most two
tags and two conversations (eight serial reads total). Do not list a whole
chat or channel to find a reply. Chat context is the exact tag only; channel
roots aren't available by ID. Mail coverage is limited to ingested messages.
"""
from collections import Counter
from contextlib import closing
import hashlib
import html
from itertools import groupby
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake as i
sys.path.pop(0)


DB = i.DB.parent.parent / "runtime-review" / "review.sqlite3"
FRESH = 3600
MAIL_LIMIT = 3


def digest(*fields):
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def open_queue():
    db = sqlite3.connect(i.DB.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    db.execute("PRAGMA temp_store=MEMORY")
    return db


def prepare(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
            ticket INTEGER PRIMARY KEY AUTOINCREMENT, work TEXT UNIQUE,
            service TEXT, version TEXT, due INTEGER, revision TEXT);
        CREATE TABLE IF NOT EXISTS candidates(
            work TEXT, revision TEXT, service TEXT, team TEXT, space TEXT,
            root TEXT, ref TEXT, status TEXT, evidence TEXT, coverage TEXT,
            PRIMARY KEY(work, revision));
    """)


def discover(queue):
    # Count changes even when a late event doesn't advance latest. A chat's
    # root is its chat ID, so never key work or collect context by that alone.
    rows = queue.execute("""
        WITH ranked AS (
            SELECT q.service,q.team,q.space,q.root,q.events,q.latest,e.ref,e.occurred,
                   row_number() OVER (PARTITION BY q.service,q.space,q.root
                                      ORDER BY e.occurred DESC,e.ref DESC) AS rank
            FROM queue q JOIN events e USING(service,team,space,root)
            WHERE q.service='mail' OR (e.mentioned=1 AND e.mine=0))
        SELECT service,team,space,root,events,latest,ref,occurred FROM ranked
        WHERE service!='mail' OR rank<=?
        ORDER BY latest DESC,service,team,space,root,rank""", (MAIL_LIMIT,))
    for key, group in groupby(rows, lambda row: row[:6]):
        service, team, space, root, count, latest = key
        if service == "mail":
            i.require(team == space == "")
            i.identifier(root, i.MAIL_ID)
            ids = tuple(i.identifier(row[6], i.MAIL_ID) for row in group)
            i.require(len(ids) == min(count, MAIL_LIMIT))
            yield digest(service, root), (service, team, space, root, ids, count, latest)
            continue
        i.require(service == "teams")
        i.identifier(space, i.SPACE)
        if team:
            i.identifier(team, i.GUID)
            i.identifier(root, i.MID)
        else:
            i.require(root == space)
        for *_, ref, when in group:
            i.identifier(ref, i.MID)
            yield digest(service, space, ref), (
                service, team, space, root, (ref,), count if team else 1, latest if team else when)


def healthy(progress, item, now):
    service, team, *_, latest = item
    sources = (["mail"] if service == "mail" else
               ["teams-mentions", "teams-channel"] if team else ["teams-mentions"])
    return all(state == "ok" and type(end) is int and latest < end and 0 <= now-end <= FRESH
               for state, end in (progress.get(key, (None, None)) for key in sources))


def complete(row):
    i.check(row)
    i.require(not any(row.get(key) for key in
                      ("nextLink", "@odata.nextLink", "hasMoreResults", "hasMore")), "partial")
    return row


def text(row):
    body = row["body"]
    if isinstance(body, dict):
        body = body["content"]
    i.require(isinstance(body, str) and 0 < len(body) <= 16384)
    if re.search(r"<(?:blockquote|script|style|pre|code)\b|^\s*>|^from:|original message",
                 body, re.I | re.M):
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", body)).split()).casefold()


def ask(value):
    return bool(re.search(r"\b(?:can|could|would) you\b[^?]{1,200}\?|"
                          r"\bplease (?:review|confirm|approve|check|decide)\b", value))


def mail(call, ids, root, count, evidence):
    if count > MAIL_LIMIT:
        return "uncertain", "limited", "partial"
    values = []
    for ref in ids:
        response = complete(call("mail", "GetMessage", {"id": ref}))
        row = response.get("message", response)
        if isinstance(row, str):
            row = json.loads(row)
        complete(row)
        i.require(row["id"] == ref and row.get("conversationId", root) == root
                  and not row.get("isDraft"))
        values.append(text(row))
        evidence.append(digest(ref, row.get("lastModifiedDateTime"), row["body"]))
    # No verified sender identity or reply relation in intake mail refs.
    if len(values) == 1 and ask(values[0]):
        return "pending", "explicit", "ingested"
    if all(re.match(r"^(?:fyi\b|for your information\b|no action required\b)", v)
           and "?" not in v and not ask(v) for v in values):
        return "informational", "notice", "ingested"
    return "uncertain", "ambiguous", "ingested"


def teams(call, team, space, root, ref, count, names, evidence):
    if not team:
        row = complete(call("teams", "GetChatMessage", {"chatId": space, "messageId": ref}))
        i.require(row.get("chatId", space) == space)
        rows = [row]
    else:
        if ref == root:
            return "uncertain", "missing-root", "partial"
        page = complete(call("teams", "ListChannelMessageReplies", {
            "teamId": team, "channelId": space, "messageId": root, "maxReplies": 25}))
        rows = page["replies"]
        i.require(isinstance(rows, list) and page["hasMoreResults"] is False
                  and count - 1 <= len(rows) <= 25)
    events = {}
    for row in rows:
        event = i.team_event(complete(row), team, space, root, names)
        mid = event[4]
        i.require(mid not in events and (not team or row.get("replyToId", root) == root))
        events[mid] = (*event[5:], row)
        evidence.append(digest(mid, row.get("lastModifiedDateTime"), row["body"]["content"]))
    when, tagged, mine, row = events[ref]
    if not tagged or mine or row["body"].get("contentType", "html").lower() != "html":
        return "uncertain", "unverified", "partial"
    coverage = "replies" if team else "tag-only"
    value = text(row)
    tags = re.findall(r"<at\b", row["body"]["content"], re.I)
    if not ask(value) or value.count("?") > 1 or len(tags) != 1:
        return "uncertain", "ambiguous", coverage
    later = sorted((t, key, own, msg) for key, (t, _, own, msg) in events.items() if t > when)
    if len({t for t, _, _, _ in events.values()}) != len(events):
        return "uncertain", "mixed", coverage
    if not later:
        return "pending", "explicit", coverage
    # Only associate an immediate reply in a single-tag thread. Even an
    # explicit acknowledgement is evidence, never an automatic close.
    if sum(tag for _, tag, _, _ in events.values()) != 1 or not later[0][2]:
        return "uncertain", "mixed", coverage
    if len(later) == 1 and text(later[0][3]):
        return "self-replied", "reply", coverage
    if len(later) == 2 and later[0][0] < later[1][0] and text(later[0][3]):
        sender = row["from"].get("id")
        confirmation = later[1][3]
        if (sender and sender == confirmation["from"].get("id") and not later[1][2]
                and re.fullmatch(r"(?:that answers my question|confirmed resolved)[.!]?",
                                 text(confirmation))):
            return "possible-resolution", "confirmed", coverage
    return "uncertain", "mixed", coverage


def run(queue, db, now, names, call=i.amcp):
    prepare(db)
    counts = Counter()
    with queue:
        queue.execute("BEGIN")
        progress = {s: (h, end) for s, h, end in queue.execute(
            "SELECT source,health,checkpoint FROM progress")}
        items = dict(discover(queue))
    # Tickets persist across runs. Changed work keeps its place, while
    # failures and periodic rechecks go to the back of their own lane.
    with db:
        absent = {work for work, in db.execute("SELECT work FROM jobs")} - items.keys()
        db.executemany("DELETE FROM jobs WHERE work=?", ((work,) for work in absent))
        for work, item in items.items():
            version = digest(item, healthy(progress, item, now))
            db.execute("""INSERT INTO jobs(work,service,version,due) VALUES (?,?,?,0)
                ON CONFLICT(work) DO UPDATE SET version=excluded.version,due=0,revision=NULL
                WHERE jobs.version!=excluded.version""", (work, item[0], version))
    for service in ("teams", "mail"):
        jobs = db.execute("""SELECT work,version FROM jobs WHERE service=? AND due<=?
                             ORDER BY ticket LIMIT 2""", (service, now)).fetchall()
        for work, version in jobs:
            if work not in items:
                continue
            item = items[work]
            _, team, space, root, ids, count, _ = item
            evidence = []
            try:
                if not healthy(progress, item, now):
                    result = "uncertain", "stale", "partial"
                elif service == "mail":
                    result = mail(call, ids, root, count, evidence)
                else:
                    result = teams(call, team, space, root, ids[0], count, names, evidence)
            except (i.Degraded, KeyError, ValueError, TypeError, AttributeError, OSError,
                    OverflowError, RecursionError):
                result = None
            with db:
                changed = db.execute("DELETE FROM jobs WHERE work=? AND version=? AND due<=?",
                                     (work, version, now))
                if not changed.rowcount:
                    continue
                revision = None
                if result:
                    revision = digest(work, version, result, sorted(evidence))
                    inserted = db.execute("INSERT OR IGNORE INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?)",
                                          (work, revision, service, team, space, root, ids[0], *result))
                    if inserted.rowcount:
                        counts[result[0]] += 1
                    if result[2] == "partial":
                        counts["partial"] += 1
                else:
                    counts["failed"] += 1
                db.execute("""INSERT INTO jobs(work,service,version,due,revision)
                              VALUES (?,?,?,?,?)""",
                           (work, service, version, now + (FRESH if result else 60), revision))
    return counts


def main():
    os.umask(0o077)
    try:
        names = {i.identifier(n, r"[a-zA-Z ]{2,64}").casefold()
                 for n in json.loads(i.REGISTRY.read_text())["me"]["displayNames"]}
        i.require(names)
        with closing(open_queue()) as queue, closing(i.connect(DB)) as db:
            counts = run(queue, db, int(time.time()), names)
        print(json.dumps(counts, sort_keys=True))
        return int(bool(counts["failed"] or counts["partial"]))
    except (OSError, sqlite3.Error, i.Degraded, ValueError, TypeError, KeyError, RecursionError):
        print('{"error":"local-state"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
