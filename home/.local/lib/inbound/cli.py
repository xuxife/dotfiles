"""inbound: one place for what reached me: Teams @-mentions and mail (the notification feed) and news in
the threads, chats, mail conversations and work items I watch. Design: hub/docs/inbound.md.

State: $INBOUND_STATE (a directory) or ~/.local/state/inbound/inbound.sqlite3.
  tick      one pass over what is due (the timer runs this every 5 minutes)
  read      feed rows, offline: same JSON, cursor and `stale` as `feed.py read`
  status    feed health, offline: same shape and exit code as `feed.py status`
  list      watched subjects and their chats; add / rm watch or stop watching one
  migrate   import an old store: --from <watch.sqlite3> or --from-feed <events.sqlite3>
  compare-feed  shadow check against a copy of the old feed
"""
import argparse
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

if not __package__:  # run as a script (python3 -I -B cli.py): the package is the directory above
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inbound import compare, core, engine, legacy, me, migrate, notices, readapi, store
from inbound.core import epoch, utc


def since(value):
    date = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise argparse.ArgumentTypeError("timezone required, e.g. 2026-12-24T06:00:00Z")
    return date.timestamp()


def window(value):
    start, _, end = value.partition("..")
    return since(start), since(end) if end else time.time()


def show(db, rows, now):
    out = []
    for r in rows:
        chats = [dict(b) for b in db.execute("SELECT session, prompted FROM bindings WHERE subject=?", (r["key"],))]
        alive = max([r["added"], r["activity"] or 0] + [b["prompted"] for b in chats])
        last = db.execute("SELECT at, actor FROM events WHERE subject=? AND attention!='noise' ORDER BY seq DESC LIMIT 1",
                          (r["key"],)).fetchone()
        out.append({"key": r["key"], "adapter": r["adapter"], "owner": r["owner"], "title": r["title"], "url": r["url"],
                    "sessions": [{"id": b["session"], "name": legacy.session_name(b["session"]),
                                  "prompted": utc(b["prompted"])} for b in chats],
                    "checked": r["checked"] and utc(r["checked"]), "ok": r["ok"] and utc(r["ok"]),
                    "ok_age_seconds": None if r["ok"] is None else int(now - r["ok"]),
                    "error": r["error"], "strikes": r["strikes"], "next_due": utc(r["next_due"]),
                    "waiting_on_others": None if r["waiting"] is None else bool(r["waiting"]),
                    "ended": r["ended"] and utc(r["ended"]), "facts": json.loads(r["facts"] or "{}"),
                    "last_news": last and f"{utc(last['at'])} {last['actor']}",
                    "expires": utc(alive + engine.EXPIRE), "card": engine.card_id(r["key"])})
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(prog="inbound", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    a = sub.add_parser("add", help="watch a Teams link, mail:<conversationId> or WI link/wi:<id>")
    a.add_argument("ref")
    a.add_argument("--session", help="chat to bind (default $COPILOT_AGENT_SESSION_ID); local or AHP id/link")
    a.add_argument("--title", help="short topic for cards and pushes")
    a.add_argument("--since", help="ISO time; messages after it count as new (default now)")
    ls = sub.add_parser("list", help="watched subjects and their chats")
    ls.add_argument("--json", action="store_true")
    rm = sub.add_parser("rm", help="stop watching")
    rm.add_argument("ref", help="key from `list` or the original link")
    sub.add_parser("status", help="feed health (offline), like feed.py status: exit 1 when a feed is stale")
    get = sub.add_parser("read", help="print feed rows (offline), like feed.py read")
    get.add_argument("--kind", choices=notices.KINDS)
    where = get.add_mutually_exclusive_group()
    where.add_argument("--since", type=since, help="received at or after this ISO time")
    where.add_argument("--cursor", type=int, help="rows after this cursor")
    get.add_argument("--limit", type=int, default=50, choices=range(1, 1001), metavar="1..1000")
    get.add_argument("--json", action="store_true")
    who = sub.add_parser("me", help="who I am (names and mail aliases for matching)")
    who.add_argument("--init", action="store_true", help="seed me.json from the triage skill's channels.json")
    cmp = sub.add_parser("compare-feed", help="compare `read` with a copy of the old feed over one window")
    cmp.add_argument("--feed", required=True, help="a copy of events.sqlite3 (sqlite3 ... '.backup')")
    cmp.add_argument("--window", type=window, help="START..END, ISO with timezone (default: the last 24 hours)")
    tick = sub.add_parser("tick", help="one pass over what is due now")
    tick.add_argument("--budget", type=int, default=engine.BUDGET, help="wall-clock seconds for the whole pass")
    mig = sub.add_parser("migrate", help="import an old store (idempotent)")
    src = mig.add_mutually_exclusive_group(required=True)
    src.add_argument("--from", dest="source", help="path to the old source-watch watch.sqlite3")
    src.add_argument("--from-feed", help="path to the old feed's events.sqlite3 (mail and mention rows)")
    mig.add_argument("--dry-run", action="store_true", help="report counts, write nothing")
    args = parser.parse_args(argv)
    now = time.time()
    core.load()
    if args.action in ("status", "read"):
        try:
            with closing(readapi.reader()) as db:
                if args.action == "status":
                    report = readapi.status(db, now)
                    print(json.dumps(report, sort_keys=True))
                    return int(bool(report["stale"]))
                result = readapi.read(db, now, args.kind, args.cursor, args.since, args.limit)
        except sqlite3.Error:
            print('{"error":"local-state","hint":"no inbound store yet or locked; retry, then check status"}')
            return 1
        print(json.dumps(result, ensure_ascii=False) if args.json else readapi.text(result))
        return 0
    if args.action == "tick":
        report = engine.tick(args.budget)
        print(json.dumps(report, ensure_ascii=False))
        if report.get("skipped") == "busy":
            return 75
        return int(any(str(v).startswith("unknown") for k, v in report.get("checked", {}).items() if k.startswith("feed:")))
    if args.action == "me":
        try:
            written, path = me.init() if args.init else (False, me.path())
            names, aliases = me.load()
        except (OSError, ValueError, KeyError, TypeError, core.Unknown) as error:
            print(json.dumps({"error": "me", "hint": f"{type(error).__name__}: no me.json or channels.json with me.displayNames"}))
            return 1
        print(json.dumps({"path": str(path), "written": written, "names": len(names), "aliases": len(aliases)}))
        return 0
    if args.action == "compare-feed":
        try:
            with closing(readapi.reader()) as db:
                report = compare.compare(db, args.feed, args.window, now)
        except sqlite3.Error as error:
            print(json.dumps({"error": "local-state", "hint": str(error)[:120]}))
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return int(not report["ok"])
    db = store.connect()
    if args.action == "migrate":
        if args.from_feed:
            added = migrate.from_feed(db, args.from_feed, args.dry_run)
        else:
            added = migrate.migrate(db, args.source, args.dry_run)
        print(json.dumps({"dry_run": args.dry_run, "added": added}))
        return 0
    if args.action == "add":
        found = core.claims(args.ref)
        if not found:
            parser.error("unsupported ref: use a Teams thread/chat link (channel links need groupId), "
                         "mail:<conversationId>, wi:<id> or a _workitems/edit/<id> link")
        name, ref = found[0]
        raw = args.session or os.environ.get("COPILOT_AGENT_SESSION_ID", "")
        session = legacy.resolve_session(db, raw) if raw else None
        if raw and not session:
            print(f"warning: could not resolve session {raw}; watching without a chat", file=sys.stderr)
        engine.add(db, name, ref, session, args.title, args.since and epoch(args.since), now)
        mapped = session and legacy.ahp_of(db, session)
        print(json.dumps({"watching": ref["key"], "adapter": name, "session": session,
                          "ahp": mapped and f"agent-host-session://ahp-session/{mapped[0]}?chat={mapped[1]}",
                          "next": "read on the next inbound tick"}, ensure_ascii=False))
        return 0
    if args.action == "rm":
        found = core.claims(args.ref)
        key = found[0][1]["key"] if found else args.ref
        known = db.execute("SELECT 1 FROM subjects WHERE key=?", (key,)).fetchone()
        engine.remove(db, key)
        if known:
            try:
                engine.upsert({"id": engine.card_id(key), "status": "已停止关注（inbound rm）。"}, "resolve")
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                pass
        print(f"{'stopped' if known else 'not watched'}: {key}")
        return 0 if known else 1
    items = show(db, db.execute("SELECT * FROM subjects ORDER BY added").fetchall(), now)
    if args.json or not items:
        print(json.dumps(items, ensure_ascii=False, indent=1) if args.json else "no watched subjects")
    for i in [] if args.json else items:
        chats = ", ".join(f"{s['name'] or s['id'][:8]}" for s in i["sessions"]) or "-"
        state = i["error"] and f"ERROR {i['error']}" or ("waiting on others" if i["waiting_on_others"] else "ok")
        print(f"{i['key'][:60]}\t{i['title'] or ''}\t{state}\tlast={i['last_news'] or '-'}\tchats={chats}"
              f"\texpires={i['expires'][:10]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
