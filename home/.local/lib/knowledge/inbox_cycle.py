"""One serial read-only pass; never schedules, sends, reserves or claims.

    timeout -k 10s 12m python3 -I -B inbox_cycle.py [--include-channel]

Refresh mail and verified Teams mentions, then drain up to three review
batches and count potential decisions. The optional seven-day channel pass
is expensive; use it separately from the frequent scans. An unscanned or
stale channel is not clearance. Exit 75 for overlap, 1 for gaps/backlog in
this pass. After a timeout check intake.py status before resuming.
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


def collect(include_channel, call):
    sources = ["mail", "teams-mentions"]
    if include_channel:
        sources.append("teams-channel")
    with closing(intake.connect(intake.DB)) as inbox:
        for source in sources:
            intake.scan(inbox, int(time.time()), call, sources=(source,))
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
    parser.add_argument("--include-channel", action="store_true",
                        help="also scan channel roots and replies")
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
            report = collect(args.include_channel, intake.amcp)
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
