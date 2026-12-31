"""inbound: watch Teams threads and chats, mail conversations and ADO work items for news.

Stage 1 of the design in hub/docs/inbound.md: it runs beside source-watch and is not wired into
the notification feed. State: $INBOUND_STATE or ~/.local/state/inbound/inbound.sqlite3.
`tick` is one pass over what is due; `migrate --from <watch.sqlite3>` imports a source-watch store.
"""
import argparse
import json
import os
import subprocess
import sys
import time

from inbound import core, engine, legacy, migrate, store
from inbound.core import epoch, utc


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
    sub.add_parser("status", help="per-subject freshness, errors and lane backoff (stale is not empty)")
    tick = sub.add_parser("tick", help="one pass over what is due now")
    tick.add_argument("--budget", type=int, default=engine.BUDGET, help="wall-clock seconds for the whole pass")
    mig = sub.add_parser("migrate", help="import a source-watch store (idempotent)")
    mig.add_argument("--from", dest="source", required=True, help="path to the old watch.sqlite3")
    mig.add_argument("--dry-run", action="store_true", help="report counts, write nothing")
    args = parser.parse_args(argv)
    now = time.time()
    core.load()
    if args.action == "tick":
        print(json.dumps(engine.tick(args.budget), ensure_ascii=False))
        return 0
    db = store.connect()
    if args.action == "migrate":
        print(json.dumps({"dry_run": args.dry_run, "added": migrate.migrate(db, args.source, args.dry_run)}))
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
    if args.action == "status":
        last = db.execute("SELECT value FROM meta WHERE name='last_run'").fetchone()
        lanes = {n[5:]: json.loads(v) for n, v in db.execute("SELECT name, value FROM meta WHERE name LIKE 'lane:%'")}
        report = {"state": str(store.state_dir()), "bark": os.environ.get("INBOUND_BARK", "on"),
                  "last_run": last and json.loads(last[0]), "lane_backoff": lanes, "subjects": items,
                  "feeds": [dict(r) for r in db.execute("SELECT * FROM subs")],
                  "unhealthy": [i["key"] for i in items if i["error"]]}
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return int(bool(report["unhealthy"]))
    if args.json or not items:
        print(json.dumps(items, ensure_ascii=False, indent=1) if args.json else "no watched subjects")
    for i in [] if args.json else items:
        chats = ", ".join(f"{s['name'] or s['id'][:8]}" for s in i["sessions"]) or "-"
        state = i["error"] and f"ERROR {i['error']}" or ("waiting on others" if i["waiting_on_others"] else "ok")
        print(f"{i['key'][:60]}\t{i['title'] or ''}\t{state}\tlast={i['last_news'] or '-'}\tchats={chats}"
              f"\texpires={i['expires'][:10]}")
    return 0
