"""Run `python3 -I -B review.py` manually. Aggregate counts only; no delivery.

The separate private review database holds immutable candidates keyed by
(work, revision). Only the matching pair in jobs is current. A NULL revision
means unexamined or failed, not cleared. Recheck intake health and freshness
before any future use. Even pending means an observed ask, not authorization
or proof it remains open outside the available context.

Each run reconciles the local queue, then examines at most two
tags and two conversations (eight serial reads total). Do not list a whole
chat or channel to find a reply. Chat context is the exact tag only; channel
roots aren't available by ID. Only mail with preview signals or missing
previews is examined. A negative preview is not proof of resolution.
`changes` counts newly recorded revisions and this run's failures. `current`
includes unchanged and waiting work. Exit 1 on partial or outstanding work,
including during a retry cooldown; never assume an empty delta means success.
"""
import argparse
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
MAIL_BODY_LIMIT = 64 * 1024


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
                   max(coalesce(s.signal,1)) OVER (PARTITION BY q.service,q.space,q.root) AS examine,
                   row_number() OVER (PARTITION BY q.service,q.space,q.root
                                      ORDER BY e.occurred DESC,e.ref DESC) AS rank
            FROM queue q JOIN events e USING(service,team,space,root)
            LEFT JOIN mail_screen s ON e.service='mail' AND e.ref=s.ref
            WHERE q.service='mail' OR (e.mentioned=1 AND e.mine=0))
        SELECT service,team,space,root,events,latest,ref,occurred FROM ranked
        WHERE service!='mail' OR (examine AND rank<=?)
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


def text(row, limit=16384):
    body = row["body"]
    if isinstance(body, dict):
        body = body["content"]
    i.require(isinstance(body, str) and 0 < len(body) <= limit)
    if re.search(r"<(?:blockquote|script|style|pre|code)\b", body, re.I):
        return ""
    content = html.unescape(re.sub(r"<[^<>]*>", "\n", body))
    if re.search(r"^\s*(?:>|from:|发件人[:：])|original message", content, re.I | re.M):
        return ""
    return " ".join(content.split()).casefold()


def mail(call, ids, root, count, evidence):
    if count > MAIL_LIMIT:
        return "uncertain", "limited", "partial"
    values = []
    for ref in ids:
        response = complete(call("mail", "GetMessage", {"id": ref}))
        # GetMessage puts a human-readable success string in "message"
        # and the structured mail in "data".
        row = response.get("data", response.get("message", response))
        if isinstance(row, str) and row.lstrip().startswith("{"):
            row = json.loads(row)
        complete(row)
        i.require(row["id"] == ref and row["conversationId"] == root, "mismatch")
        i.require(row.get("isDraft", False) is False)
        body = row["body"]
        if isinstance(body, dict):
            body = body["content"]
        if isinstance(body, str) and len(body) > MAIL_BODY_LIMIT:
            return "uncertain", "oversized", "partial"
        values.append(text(row, MAIL_BODY_LIMIT))
        evidence.append(digest(ref, row.get("lastModifiedDateTime"), row["body"]))
    # No verified sender identity or reply relation in intake mail refs.
    if len(values) == 1 and i.explicit_ask(values[0]) and len(re.findall("[?？]", values[0])) <= 1:
        return "pending", "explicit", "ingested"
    if all(re.match(r"^(?:fyi\b|for your information\b|no action required\b)", v)
           and not re.search("[?？]", v) and not i.explicit_ask(v) for v in values):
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
    if not i.explicit_ask(value) or len(re.findall("[?？]", value)) > 1 or len(tags) != 1:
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


def run(queue, db, now, names, call=i.amcp, *, recheck_partial=False):
    prepare(db)
    counts = Counter()
    with queue:
        queue.execute("BEGIN")
        progress = {s: (h, end) for s, h, end in queue.execute(
            "SELECT source,health,checkpoint FROM progress")}
        items = dict(discover(queue))
    # Keep one slot for the oldest ticket, even under constant new arrivals.
    # Use the other for new/changed work ahead of a large refresh backlog.
    with db:
        absent = {work for work, in db.execute("SELECT work FROM jobs")} - items.keys()
        db.executemany("DELETE FROM jobs WHERE work=?", ((work,) for work in absent))
        for work, item in items.items():
            version = digest(item, healthy(progress, item, now))
            db.execute("""INSERT INTO jobs(work,service,version,due) VALUES (?,?,?,0)
                ON CONFLICT(work) DO UPDATE SET version=excluded.version,due=0,revision=NULL
                WHERE jobs.version!=excluded.version""", (work, item[0], version))
        if recheck_partial:
            db.execute("""UPDATE jobs SET due=0 WHERE EXISTS (
                SELECT 1 FROM candidates c WHERE c.work=jobs.work
                AND c.revision=jobs.revision AND c.coverage='partial')""")
    for service in ("teams", "mail"):
        jobs = db.execute("""WITH ready AS (
                SELECT ticket,work,version,due FROM jobs WHERE service=? AND due<=?)
            SELECT work,version FROM ready
            ORDER BY ticket=(SELECT min(ticket) FROM ready) DESC,due=0 DESC,ticket
            LIMIT 2""", (service, now)).fetchall()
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
            except i.Degraded as error:
                reason = str(error)
                if reason not in {"timeout", "auth", "failed", "throttled", "unavailable",
                                  "partial", "mismatch"}:
                    reason = "malformed"
                result = None
            except (KeyError, ValueError, TypeError, AttributeError, OSError,
                    OverflowError, RecursionError):
                reason = "malformed"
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
                    counts["error_" + reason] += 1
                db.execute("""INSERT INTO jobs(work,service,version,due,revision)
                              VALUES (?,?,?,?,?)""",
                           (work, service, version, now + (FRESH if result else 60), revision))
    return counts


def summary(db, changes):
    active = Counter()
    for status, coverage in db.execute(
            "SELECT status,coverage FROM jobs LEFT JOIN candidates USING(work,revision)"):
        active[status or "awaiting_review"] += 1
        if coverage == "partial":
            active["partial"] += 1
    return {"changes": changes, "current": active}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recheck-partial", action="store_true",
                        help="include incomplete reviews without waiting for the next refresh")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        names = {i.identifier(n, r"[a-zA-Z ]{2,64}").casefold()
                 for n in json.loads(i.REGISTRY.read_text())["me"]["displayNames"]}
        i.require(names)
        with closing(open_queue()) as queue, closing(i.private_db(DB)) as db:
            counts = run(queue, db, int(time.time()), names, recheck_partial=args.recheck_partial)
            report = summary(db, counts)
        print(json.dumps(report, sort_keys=True))
        current = report["current"]
        return int(bool(counts["failed"] or current["partial"] or current["awaiting_review"]))
    except (OSError, sqlite3.Error, i.Degraded, ValueError, TypeError, KeyError, RecursionError):
        print('{"error":"local-state"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
