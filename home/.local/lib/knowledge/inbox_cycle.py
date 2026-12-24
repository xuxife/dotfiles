"""One serial read-only pass; never schedules, sends, reserves or claims.

    timeout -k 10s 12m python3 -I -B inbox_cycle.py [--include-channel | --channel-if-needed]

Refresh mail and verified Teams mentions, then drain up to three review
batches and count potential decisions. The optional seven-day channel pass
is expensive. --channel-if-needed scans it if missing, unhealthy, at least
12 hours old, or a verified channel reply tag crossed its checkpoint. This
does not extend decision freshness. An unscanned or stale channel is not
clearance. Each source has a BUDGET-second wall-clock cap and its own lock:
a source busy in feed.py refresh is skipped, and one that runs out keeps its
checkpoint and retries a smaller window next time. Exit 75 for overlap, 1 for gaps/backlog in this pass. After a
timeout check intake.py status before resuming.
"""
import argparse
from collections import Counter
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decisions
import intake
import review
sys.path.pop(0)

BUDGET = 240


def channel_due(inbox, now):
    row = inbox.execute("SELECT checkpoint,health FROM progress WHERE source='teams-channel'").fetchone()
    if not row or row[1] != "ok" or row[0] is None or not 0 <= now - row[0] < intake.DAY // 2:
        return True
    return inbox.execute("""SELECT 1 FROM events
        WHERE service='teams' AND team!='' AND ref!=root AND mentioned=1 AND mine=0
        AND occurred>=? LIMIT 1""", (row[0],)).fetchone() is not None


def collect(include_channel, call, *, channel_if_needed=False):
    sources = ["mail", "teams-mentions"]
    with closing(intake.connect(intake.DB)) as inbox:
        for source in sources:
            intake.scan(inbox, int(time.time()), call, sources=(source,), budget=BUDGET)
        now = int(time.time())
        if include_channel or (channel_if_needed and channel_due(inbox, now)):
            sources.append("teams-channel")
            intake.scan(inbox, now, call, sources=("teams-channel",), budget=BUDGET)
        report = intake.status(inbox)
        checkpoints = dict(inbox.execute("SELECT source,checkpoint FROM progress"))
    report["scanned"] = sources
    names = intake.display_names(json.loads(intake.REGISTRY.read_text()))
    with closing(review.open_queue()) as queue, closing(intake.private_db(review.DB)) as jobs:
        changes = Counter()
        for _ in range(3):
            now = int(time.time())
            batch = review.run(queue, jobs, now, names, call)
            changes.update(batch)
            due, = jobs.execute("SELECT count(*) FROM jobs WHERE due<=?", (now,)).fetchone()
            if not due or batch["failed"] or batch["profile_auth"]:
                break
        report.update(review.summary(jobs, changes))
        with closing(intake.private_db(decisions.DB)) as db, queue, jobs, db:
            report["decisions"] = decisions.run(db, queue, jobs, ["status"])
        now = int(time.time())
        report["due"], = jobs.execute("SELECT count(*) FROM jobs WHERE due<=?", (now,)).fetchone()
    report["stale"] = [source for source in intake.SOURCES if checkpoints.get(source) is None
                       or not 0 <= now - checkpoints[source] <= review.FRESH]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument("--include-channel", action="store_true",
                         help="also scan channel roots and replies")
    channel.add_argument("--channel-if-needed", action="store_true",
                         help="refresh on an uncovered channel reply tag, a gap, or after 12 hours")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        intake.DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = os.open(intake.DB.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print('{"error":"busy"}')
                return 75
            report = collect(args.include_channel, intake.amcp, channel_if_needed=args.channel_if_needed)
        finally:
            os.close(lock)
    except (OSError, sqlite3.Error, intake.Degraded, ValueError, TypeError, KeyError,
            AttributeError, OverflowError, RecursionError):
        print('{"error":"local-state"}')
        return 1
    print(json.dumps(report, sort_keys=True))
    incomplete = any(report["sources"][s] != "ok" or s in report["stale"]
                     for s in report["scanned"])
    return int(bool(incomplete or report["due"] or report["changes"]["failed"]
                    or report["current"]["partial"] or report["current"]["awaiting_review"]))


if __name__ == "__main__":
    raise SystemExit(main())
