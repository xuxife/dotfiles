"""Run `python3 -I -B review.py` manually. Aggregate counts only; no delivery.

The separate private review database holds immutable candidates keyed by
(work, revision). Only the matching pair in jobs is current. A NULL revision
means unexamined or failed, not cleared. Recheck intake health and freshness
before any future use. Even pending means an observed ask, not authorization
or proof it remains open outside the available context.

Each run reconciles the local queue, then examines at most two
tags and two conversations (eight serial reads total, including at most
one signed-in profile read, kept in memory only). Do not list a whole
chat or channel to find a reply. Chat context is the exact tag only; channel
roots aren't available by ID. Only mail with preview signals or missing
previews is examined. A negative preview is not proof of resolution.
Mail coverage `ingested` means only that all locally queued refs for this
conversation were read, not that Sent Items was searched or that no later
reply exists. A direct ask is an observation, not an unanswered-work verdict.
Even a linked sent reply isn't resolution. GetMessage flattens senders and
omits draft, Bcc and header evidence. Use one-second Graph projections
with exact message, conversation and timestamp checks instead.
`changes` counts newly recorded revisions and this run's failures. `current`
includes unchanged and waiting work. Exit 1 on partial or outstanding work,
including during a retry cooldown; never assume an empty delta means success.
After two matching non-pending assessments of the same mail refs, or two
identical tag-only reviews, due=NULL means dormant, not resolved.
`current.dormant` is a subset of current statuses. New input reactivates
work. To audit edits without a new event, pass
--recheck-dormant once, then drain with normal bounded runs.
"""
import argparse
from collections import Counter
from contextlib import closing
from functools import cache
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


def smtp(value):
    if isinstance(value, str) and len(value) <= 254 and re.fullmatch(
            r"[\w+-]+(?:\.[\w+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
            value, re.I | re.ASCII):
        return value.lower()


def mail_addresses(call, counts):
    """Only Graph mailbox addresses, not display names or sign-in aliases."""
    try:
        response = complete(call("m365-user", "GetMyDetails", {"select": "mail,proxyAddresses"}))
        profile = complete(response.get("data", response))
    except i.Degraded as error:
        counts["profile_" + error_kind(error)] += 1
        return set()
    primary = smtp(profile.get("mail"))
    proxies = profile.get("proxyAddresses")
    if not primary or not isinstance(proxies, list) or not all(isinstance(p, str) for p in proxies):
        return set()
    if [smtp(p[5:].strip()) for p in proxies if p.startswith("SMTP:")] != [primary]:
        return set()
    addresses = {smtp(p[5:].strip()) for p in proxies if p[:5].lower() == "smtp:"}
    return addresses if None not in addresses else set()


def mail_headers(row):
    fields = row.get("internetMessageHeaders", [])
    i.require(isinstance(fields, list))
    for field in fields:
        i.require(isinstance(field, dict) and isinstance(field.get("value"), str))
        i.identifier(field.get("name"), r"[!-9;-~]+")  # RFC 5322: printable ASCII except space and colon
        yield field["name"].lower(), field["value"]


def mail_parties(row):
    def address(person):
        email = person.get("emailAddress") if isinstance(person, dict) else None
        return smtp(email.get("address")) if isinstance(email, dict) else None

    sender = address(row.get("sender"))
    to = row.get("toRecipients")
    if any(name.startswith("list-") or (name == "auto-submitted" and value.lower() != "no")
           for name, value in mail_headers(row)):
        return None
    if (sender and sender == address(row.get("from")) and isinstance(to, list)
            and len(to) == 1 and row.get("ccRecipients") == [] and row.get("bccRecipients") == []):
        recipient = address(to[0])
        if recipient:
            return sender, recipient


def linked_reply(ask, reply):
    # Never substitute a subject, conversation ID, References or quoted text.
    parent, child = ask.get("internetMessageId"), reply.get("internetMessageId")
    if parent == child or not all(isinstance(mid, str) and re.fullmatch(r"<[^<>\s@]+@[^<>\s@]+>", mid)
                                  for mid in (parent, child)):
        return False
    parents = [value for name, value in mail_headers(reply) if name == "in-reply-to"]
    return (parents == [parent] and i.timestamp(ask["sentDateTime"])
            <= i.timestamp(ask["receivedDateTime"]) < i.timestamp(reply["sentDateTime"]))


def mail_detail(call, queue, root, ref):
    when, = queue.execute("""SELECT occurred FROM events
        WHERE service='mail' AND space='' AND root=? AND ref=?""", (root, ref)).fetchone()
    query = ("?$select=id,conversationId,receivedDateTime,sentDateTime,lastModifiedDateTime,"
             "isDraft,from,sender,toRecipients,ccRecipients,bccRecipients,internetMessageId,"
             "internetMessageHeaders,body&$filter="
             f"receivedDateTime ge {i.utc(int(when))} and receivedDateTime lt {i.utc(int(when)+1)}"
             " and isDraft eq false&$top=2")
    page = complete(call("mail", "SearchMessagesQueryParameters", {"queryParameters": query}))
    rows = complete(json.loads(page["rawResponse"]))["value"]
    i.require(page["hasMoreResults"] is False and isinstance(rows, list) and len(rows) <= 2, "partial")
    matches = [row for row in rows if complete(row)["id"] == ref]
    i.require(len(matches) == 1, "mismatch")
    row, = matches
    i.require(row["conversationId"] == root, "mismatch")
    if not row.get("receivedDateTime") or i.timestamp(row["receivedDateTime"]) != when:
        raise i.Degraded("mismatch")
    return row


def mail(call, queue, ids, root, count, latest, evidence, addresses):
    if count > MAIL_LIMIT:
        return "uncertain", "limited", "partial"
    rows, values = [], []
    for ref in ids:
        row = mail_detail(call, queue, root, ref)
        if (row.get("isDraft") is not False
                or row.get("@odata.type", "#microsoft.graph.message") != "#microsoft.graph.message"):
            return "uncertain", "unverified", "partial"
        body = row["body"]
        if isinstance(body, dict):
            if body.get("contentType", "").lower() not in ("text", "html"):
                return "uncertain", "unverified", "partial"
            body = body["content"]
        if isinstance(body, str) and len(body) > MAIL_BODY_LIMIT:
            return "uncertain", "oversized", "partial"
        value = text(row, MAIL_BODY_LIMIT)
        if (re.search(r"divRplyFwdMsg|gmail_quote|forwarded message|wrote:|写道[:：]", body, re.I)
                or re.search(r'(?:^|\s)["“「‘]', value)):
            value = ""
        rows.append(row)
        values.append(value)
        evidence.append(digest(ref, row.get("lastModifiedDateTime"), row["body"]))
    # Newest first. Only a singleton or a single explicitly linked response
    # can justify a profile read, leaving room within the eight-call budget.
    if (len(rows) <= 2 and i.explicit_ask(values[-1])
            and len(re.findall("[?？]", values[-1])) <= 1):
        parties = mail_parties(rows[-1])
        if not parties:
            return "uncertain", "unverified", "ingested"
        sender, recipient = parties
        newest = rows[0]
        if not (newest.get("sentDateTime") and newest.get("receivedDateTime")
                and i.timestamp(newest["sentDateTime"]) <= i.timestamp(newest["receivedDateTime"]) == latest):
            return "uncertain", "unverified", "partial"
        if len(rows) == 2 and not (values[0] and mail_parties(newest) == (recipient, sender)
                                   and linked_reply(rows[-1], newest)):
            return "uncertain", "mixed", "ingested"
        own = addresses()
        if not own:
            return "uncertain", "unverified", "partial"
        if sender in own:
            return "uncertain", "self", "ingested"
        if recipient not in own:
            return "uncertain", "indirect", "ingested"
        if len(rows) == 2:
            return "self-replied", "reply", "ingested"
        return "pending", "direct-ask", "ingested"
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


def error_kind(error):
    reason = str(error)
    if reason in {"timeout", "auth", "failed", "throttled", "unavailable", "partial", "mismatch"}:
        return reason
    return "malformed"


def run(queue, db, now, names, call=i.amcp, *, recheck_partial=False, recheck_dormant=False):
    prepare(db)
    counts = Counter()
    addresses = cache(lambda: mail_addresses(call, counts))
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
        if recheck_dormant:
            db.execute("UPDATE jobs SET due=0,revision=NULL WHERE due IS NULL")
        for work, item in items.items():
            # An outage alone must not wake the entire history on recovery.
            live = digest(item, True)
            version = live if healthy(progress, item, now) else digest(item, False)
            db.execute("""INSERT INTO jobs(work,service,version,due) VALUES (?,?,?,0)
                ON CONFLICT(work) DO UPDATE SET version=excluded.version,due=0,revision=NULL
                WHERE jobs.version!=excluded.version AND (jobs.due IS NOT NULL OR jobs.version!=?)""",
                       (work, item[0], version, live))
        # Unbind old body-only pending mail, including jobs beyond this run's
        # budget. Keep historical revisions and the intake version intact.
        db.execute("""UPDATE jobs SET due=0,revision=NULL WHERE service='mail' AND EXISTS (
            SELECT 1 FROM candidates c WHERE c.work=jobs.work AND c.revision=jobs.revision
            AND c.status='pending' AND c.evidence='explicit')""")
        if recheck_partial:
            db.execute("""UPDATE jobs SET due=0 WHERE EXISTS (
                SELECT 1 FROM candidates c WHERE c.work=jobs.work
                AND c.revision=jobs.revision AND c.coverage='partial')""")
    for service in ("teams", "mail"):
        jobs = db.execute("""WITH ready AS (
                SELECT ticket,work,version,due,revision FROM jobs WHERE service=? AND due<=?)
            SELECT work,version,revision,status,evidence,coverage
            FROM ready LEFT JOIN candidates USING(work,revision)
            ORDER BY ticket=(SELECT min(ticket) FROM ready) DESC,due=0 DESC,ticket
            LIMIT 2""", (service, now)).fetchall()
        for work, version, previous, *prior_result in jobs:
            if work not in items:
                continue
            item = items[work]
            _, team, space, root, ids, count, latest = item
            evidence = []
            try:
                if not healthy(progress, item, now):
                    result = "uncertain", "stale", "partial"
                elif service == "mail":
                    result = mail(call, queue, ids, root, count, latest, evidence, addresses)
                else:
                    result = teams(call, team, space, root, ids[0], count, names, evidence)
            except i.Degraded as error:
                reason = error_kind(error)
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
                due = now + 60
                if result:
                    revision = digest(work, version, result, sorted(evidence))
                    due = now + FRESH
                    # Graph projections can vary across reads. Keep the new
                    # revision, but don't poll the same mail assessment forever.
                    if result[0] != "pending" and (
                            (result[2] == "ingested" and result == tuple(prior_result))
                            or (result[2] == "tag-only" and revision == previous)):
                        due = None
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
                           (work, service, version, due, revision))
    return counts


def summary(db, changes):
    active = Counter()
    for status, coverage, due in db.execute(
            "SELECT status,coverage,due FROM jobs LEFT JOIN candidates USING(work,revision)"):
        active[status or "awaiting_review"] += 1
        if coverage == "partial":
            active["partial"] += 1
        if due is None:
            active["dormant"] += 1
    return {"changes": changes, "current": active}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recheck-partial", action="store_true",
                        help="include incomplete reviews without waiting for the next refresh")
    parser.add_argument("--recheck-dormant", action="store_true",
                        help="requeue all dormant reviews once; drain in normal bounded batches")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        names = i.display_names(json.loads(i.REGISTRY.read_text()))
        with closing(open_queue()) as queue, closing(i.private_db(DB)) as db:
            counts = run(queue, db, int(time.time()), names, recheck_partial=args.recheck_partial,
                         recheck_dormant=args.recheck_dormant)
            report = summary(db, counts)
        print(json.dumps(report, sort_keys=True))
        current = report["current"]
        return int(bool(counts["failed"] or current["partial"] or current["awaiting_review"]))
    except (OSError, sqlite3.Error, i.Degraded, ValueError, TypeError, KeyError, RecursionError):
        print('{"error":"local-state"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
