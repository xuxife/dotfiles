"""Parity replay: the same synthetic world is fed to source-watch (old) and inbound (new), each with
its own store and a fake board, and every observable result must match: report lines, cards,
Bark calls, stored state, expiry and injection. The one intended difference is pinned in its own test. Mail conversations differ in the source only:
the old engine reads the feed table, the new one reads the mail through its feed (same cards, same state)."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from support import T, WHO, core, engine, legacy, mail_page, mail_row, store
from inbound import graph, migrate
from inbound.core import Unknown

sources, intake = legacy.borrow("sources"), legacy.borrow("intake")

SPACE = "19:813211c8a8f74e1c922c4fa932435933@thread.skype"
TEAM = "e121dbfd-0ec1-40ea-8af5-26075f6a731b"
THREAD = f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040?groupId={TEAM}&parentMessageId=1797960206040"
THREAD2 = THREAD.replace("1797960206040", "1797960206041")
DM = "https://teams.microsoft.com/l/chat/19:a1_b2@unq.gbl.spaces/0"
GROUP = "https://teams.microsoft.com/l/chat/19:abc@thread.v2/0"
MAIL = "mail:AAQkADAwATM0MDAAMS1hZmE="
WI = "https://example.test/org/_workitems/edit/41000001"
DM_ID, GROUP_ID, CONV = "19:a1_b2@unq.gbl.spaces", "19:abc@thread.v2", "AAQkADAwATM0MDAAMS1hZmE="


def when(offset):
    return core.utc(T + offset)


def row(id, author, offset, body="hello", mention=None, deleted=False):
    text = body if mention is None else f"<p><at id=\"0\">{mention}</at> {body}</p>"
    return {"id": str(id), "messageType": "message", "createdDateTime": when(offset),
            "from": {"user": {"displayName": author}}, "body": {"content": text},
            "deletedDateTime": when(offset) if deleted else None}


def cursor(key, value):
    """Work items have no cursor in the new engine: the event log and its timestamps replace it."""
    return None if key.startswith("wi:") else value


class Board:
    """A fake Hub board plus the Bark calls: what each side asked for."""

    def __init__(self):
        self.state, self.calls, self.barks = {}, [], []

    def upsert(self, item, mode="upsert"):
        prev = self.state.get(item["id"])
        # Intended differences: the resource suffix, and a mail excerpt without source-watch's "subject: " prefix.
        item = {**item, "resource": item.get("resource", "").replace(" · source-watch", " · inbound")}
        item = json.loads(json.dumps(item, ensure_ascii=False).replace("「subject: ", "「"))
        self.calls.append((mode, item))
        if mode != "resolve":
            self.state[item["id"]] = item["state"]
        elif prev and prev != "resolved":
            self.state[item["id"]] = "resolved"
        return {"id": item["id"], "prev": prev, "mode": mode}

    def bark(self, local, message):
        self.barks.append((local, message))
        return "dry"

    def take(self):
        calls, barks, self.calls, self.barks = self.calls, self.barks, [], []
        return calls, barks


class Replay(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        base = self.dir.name
        for sub in ("old", "new", "xdg"):
            os.mkdir(f"{base}/{sub}")
        env = {"SOURCE_WATCH_STATE": f"{base}/old", "INBOUND_STATE": f"{base}/new", "COPILOT_HOME": base,
               "XDG_STATE_HOME": f"{base}/xdg", "SOURCE_WATCH_BARK": "off", "INBOUND_BARK": "off"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(patch.dict(core.ADAPTERS, clear=True))
        self.enterContext(patch.object(core, "FEEDS", []))
        self.enterContext(patch.object(core, "CADENCE", {}))
        core.load()
        core.FEEDS[:] = []  # a test that wants the mail feed turns it on
        self.enterContext(patch.object(sources, "host_map", return_value=None))
        self.old_board, self.new_board = Board(), Board()
        for module, board in ((sources, self.old_board), (engine, self.new_board)):
            self.enterContext(patch.object(module, "upsert", board.upsert))
            self.enterContext(patch.object(module, "bark", board.bark))
        # The shared fake world, read through the same amcp, feed database and ADO calls by both engines.
        self.threads, self.chats, self.broken = {}, {}, {}
        self.wi = {"title": "Synthetic item", "comments": []}
        self.feed_path = f"{base}/feed.sqlite3"
        self.make_feed()
        self.mailbox = []
        self.enterContext(patch.object(intake, "amcp", self.amcp))
        self.enterContext(patch.object(graph, "amcp", self.graph))
        self.enterContext(patch.object(intake, "DB", Path(self.feed_path)))
        self.enterContext(patch.object(subprocess, "run", self.ado))
        self.old, self.new = sources.connect(), store.connect()
        self.addCleanup(self.old.close)
        self.addCleanup(self.new.close)

    # -- the world -----------------------------------------------------------------------

    def amcp(self, server, tool, args):
        key = args.get("messageId") or args.get("chatId")
        if key in self.broken:
            raise intake.Degraded(self.broken[key])
        if tool == "ListChannelMessageReplies":
            return {"replies": self.threads.get(key, [])}
        return {"messages": self.chats.get(key, [])}

    def graph(self, server, tool, args):
        """The new engine's amcp: the same world, with source-watch's Degraded as Unknown."""
        if server == "mail":
            return mail_page(self.mailbox, args)
        try:
            return self.amcp(server, tool, args)
        except intake.Degraded as error:
            raise Unknown(str(error)) from None

    def ado(self, argv, **kw):
        action = json.loads(argv[4])
        if action["action"] == "get":
            body = {"fields": {"System.Title": self.wi["title"], "System.State": "Active", "System.Description": "<p>d</p>"}}
        else:
            body = {"comments": [{"id": c[0], "createdDate": when(c[1]), "createdBy": {"displayName": c[2]}, "text": c[3]}
                                 for c in self.wi["comments"]]}
        return SimpleNamespace(stdout=json.dumps({"content": [{"text": json.dumps(body)}]}), returncode=0)

    def make_feed(self):
        db = sqlite3.connect(self.feed_path)
        db.executescript("""CREATE TABLE progress(source TEXT PRIMARY KEY, anchor INTEGER, checkpoint INTEGER, health TEXT);
            CREATE TABLE feed(cursor INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT, root TEXT, occurred REAL,
                              sender TEXT, subject TEXT);
            INSERT INTO progress VALUES ('mail', 0, 0, 'ok');""")
        db.commit()
        db.close()

    def mail(self, offset, sender, subject):
        """One message in the conversation: a feed row for source-watch, a Graph message for inbound."""
        db = sqlite3.connect(self.feed_path)
        db.execute("INSERT INTO feed(service, root, occurred, sender, subject) VALUES ('mail',?,?,?,?)",
                   (CONV, T + offset, sender, subject))
        db.commit()
        db.close()
        self.mailbox.append(mail_row(len(self.mailbox) + 1, CONV, T + offset, sender, subject))

    # -- driving both engines ----------------------------------------------------------------

    def watch(self, text, session="s1", title=None, since=T, now=T, both=True):
        old = sources.parse(text)
        (name, ref), = core.claims(text)
        self.assertEqual(old["key"], ref["key"])
        sources.add(self.old, old, session, title, since, now)
        if both:
            engine.add(self.new, name, ref, session, title, since, now)
        return ref["key"]

    def step(self, now, old_only=False, feeds=False):
        """One pass of each engine. feeds=True: the new one also runs the mail feed, so its report has extra
        `feed:` lines and the mail subject's schedule and cursor are the feed's, not the subject's."""
        old = sources.refresh(self.old, now=now, who=WHO)
        if old_only:
            return old
        new = engine.tick(now=now, who=WHO)
        shown = {k: v for k, v in new["checked"].items() if not (feeds and k.startswith("feed:"))}
        for field, got in (("checked", shown), ("deferred", new["deferred"]), ("pruned", new["pruned"])):
            if field != "checked" or not feeds:
                self.assertEqual(old[field], got, f"{field} at +{now - T}")
        self.same_effects(now, feeds)
        return new

    def same_effects(self, now, narrow=False):
        self.last = self.new_board.calls, self.new_board.barks
        self.assertEqual(self.old_board.take(), self.new_board.take())
        self.assertEqual(self.old_board.state, self.new_board.state)
        old, new = self.old_state(), self.new_state()
        if narrow:
            for state in (old, new):
                for key, v in state.items():
                    for gone in ("due", "cursor", "ok", "strikes", "error"):
                        v.pop(gone)
                    v["messages"] = [m[1:] for m in v["messages"]]
        self.assertEqual(old, new)

    def old_state(self):
        out = {}
        for r in self.old.execute("SELECT * FROM sources"):
            due = r["retry"] if r["error"] else r["checked"] and r["checked"] + sources.INTERVAL[r["kind"]] or 0
            due = None if r["key"].startswith("mail:") else due  # inbound's mail comes from its feed: no schedule of its own
            msgs = [(m["pos"], m["at"], m["author"], m["mine"], m["mentioned"], m["text"].removeprefix("subject: "))
                    for m in self.old.execute("SELECT * FROM messages WHERE key=? ORDER BY pos", (r["key"],))]
            bound = {b["session"]: b["prompted"] for b in self.old.execute("SELECT * FROM bindings WHERE key=?", (r["key"],))}
            out[r["key"]] = dict(waiting=r["waiting"], activity=r["activity"], strikes=r["strikes"], error=r["error"],
                                 due=due, bark=r["bark"], title=r["title"], cursor=cursor(r["key"], r["pos"]), ok=r["ok"] is not None,
                                 messages=msgs, bound=bound)
        return out

    def new_state(self):
        out = {}
        for r in self.new.execute("SELECT * FROM subjects"):
            msgs = [(int(e["id"]) if e["id"].isdigit() else 0, e["at"], e["actor"], e["mine"], e["kind"] == "mention", e["text"])
                    for e in self.new.execute("SELECT * FROM events WHERE subject=? ORDER BY seq", (r["key"],))]
            bound = {b["session"]: b["prompted"] for b in self.new.execute("SELECT * FROM bindings WHERE subject=?", (r["key"],))}
            out[r["key"]] = dict(waiting=r["waiting"], activity=r["activity"], strikes=r["strikes"], error=r["error"],
                                 due=None if r["key"].startswith("mail:") else r["next_due"], bark=r["bark"], title=r["title"],
                                 cursor=cursor(r["key"], r["cursor"]),
                                 ok=r["ok"] is not None, messages=msgs, bound=bound)
        return out

    def prompt(self, session, text, now, **kw):
        old = sources.on_prompt(session, text, now=now, **kw)
        new = engine.on_prompt(session, text, now=now, skip={sources.parse(f"wi:{i}")["key"] for i in kw.get("skip", ())})
        swap = lambda lines: [l.replace("«subject: ", "«") for l in lines if "now watches" not in l]
        self.assertEqual(swap(old), swap(new))
        return old


class ChatsAndThreads(Replay):
    def test_channel_thread_reply_after_i_spoke_last(self):
        key = self.watch(THREAD, title="Synthetic topic")
        root = "1797960206040"
        self.threads[root] = [row(1, "Niranjan", -50), row(2, "Reader", -10)]
        self.step(T + 300)
        self.assertEqual((self.new_state()[key]["waiting"], self.last), (1, ([], [])))
        self.threads[root] += [row(3, "Niranjan", 500, "need <b>your</b> answer")]
        self.step(T + 600)
        (mode, card), = self.last[0]
        self.assertEqual((mode, card["priority"], card["state"], card["id"]), ("upsert", "high", "action-needed", sources.card_id(key)))
        self.assertEqual(card["issue"], "Niranjan 回复了：Synthetic topic")
        self.assertIn("「need your answer」", card["evidence"])
        self.assertEqual(self.last[1], [("s1", "Niranjan 回复了你在等的 Teams 帖子：Synthetic topic")])
        self.threads[root] += [row(4, "Bob", 800, mention="Reader")]
        self.step(T + 900)
        self.assertEqual((len(self.last[0]), self.last[1]), (1, []))  # a card, but no second Bark within the hour
        self.threads[root] += [row(5, "Bob", 4000, mention="Reader")]
        report = self.step(T + 4300)
        self.assertEqual(report["checked"][key], "ok:1 new card=action-needed bark=dry")
        self.assertEqual(self.last[1], [("s1", "Bob 在 Teams 帖子 里 @了你：Synthetic topic")])

    def test_dm_and_group_chat_name_their_links_and_mentions_bark(self):
        dm, group = self.watch(DM, title="DM topic"), self.watch(GROUP, title="Group topic")
        self.chats[DM_ID] = [row(1, "Li Ma", -20)]
        self.chats[GROUP_ID] = [row(1, "Ann", -20), row(2, "Reader", -10)]
        self.step(T + 300)
        self.chats[DM_ID] += [row(2, "Li Ma", 400)]
        self.chats[GROUP_ID] += [row(3, "Ann", 410), row(4, "Reader", 420, deleted=True), row(5, "Cy", 430, mention="Reader")]
        self.step(T + 600)
        refs = {c["id"]: c["refs"][0]["label"] for _, c in self.last[0]}
        self.assertEqual(refs, {sources.card_id(dm): "Li Ma", sources.card_id(group): "Group topic"})
        self.assertEqual(self.last[1], [("s1", "Cy 回复了你在等的 Teams 聊天：Group topic")])  # the DM was not waiting

    def test_user_answered_in_the_same_batch(self):
        key = self.watch(THREAD)
        self.threads["1797960206040"] = [row(1, "Niranjan", -50)]
        self.step(T + 300)
        self.threads["1797960206040"] += [row(2, "Niranjan", 100), row(3, "Reader", 500)]
        report = self.step(T + 600)
        self.assertEqual(report["checked"][key], "ok:2 new card=resolve")

    def test_unknown_and_empty_reads_back_off_and_are_never_quiet(self):
        key = self.watch(THREAD)
        self.threads["1797960206040"] = [row(1, "Reader", -50)]
        self.step(T + 300)
        self.threads["1797960206040"] = []
        report = self.step(T + 600)
        self.assertEqual(report["checked"][key], "unknown:empty")
        self.assertEqual(self.step(T + 700)["checked"], {})
        self.threads["1797960206040"] = [row(1, "Reader", -50), row(2, "Niranjan", 800)]
        self.broken["1797960206040"] = "malformed"
        self.assertEqual(self.step(T + 900)["checked"][key], "unknown:malformed")
        del self.broken["1797960206040"]
        self.assertEqual(self.step(T + 1500)["checked"][key], "ok:1 new card=new bark=dry")

    def test_throttle_defers_the_other_teams_source(self):
        first, second = self.watch(THREAD), self.watch(THREAD2)
        self.broken["1797960206040"] = self.broken["1797960206041"] = "throttled"
        report = self.step(T + 300)
        self.assertEqual((len(report["checked"]), report["deferred"]), (1, 1))

    def test_a_throttled_lane_stays_blocked_where_source_watch_only_skipped_the_pass(self):
        first, second = self.watch(THREAD), self.watch(THREAD2)
        self.threads["1797960206041"] = [row(1, "Niranjan", 100)]
        self.broken["1797960206040"] = "throttled"
        self.step(T + 300)
        del self.broken["1797960206040"]
        old = sources.refresh(self.old, now=T + 400, who=WHO)["checked"]
        new = engine.tick(now=T + 400, who=WHO)
        self.assertEqual(list(old), [second])  # old: the next pass retries at once
        self.assertEqual((new["checked"], new["deferred"]), ({}, 1))
        new = engine.tick(now=T + 601, who=WHO)  # the five minutes are over
        self.assertEqual(sorted(new["checked"]), sorted([first, second]))


class MailAndWorkItems(Replay):
    def test_mail_conversation(self):
        core.FEEDS[:] = ["mail"]
        key = self.watch(MAIL, title="Mail topic")
        self.mail(-100, "other@example.test", "Re: synthetic")
        self.mail(-50, "reader@example.test", "Re: synthetic")
        self.step(T + 10, feeds=True)
        self.mail(100, "other@example.test", "Re: synthetic")
        self.step(T + 300, feeds=True)
        (mode, card), = self.last[0]
        self.assertEqual((mode, card["id"], card["state"]), ("upsert", sources.card_id(key), "action-needed"))
        self.mail(400, "reader@example.test", "Re: synthetic")
        self.step(T + 600, feeds=True)  # I answered: the card resolves
        self.assertEqual(self.new_board.state[sources.card_id(key)], "resolved")
        self.mail(700, "other@example.test", "Re: synthetic")
        self.mail(710, "reader@example.test", "Re: synthetic")
        self.step(T + 900, feeds=True)
        self.assertEqual(([m for m, _ in self.last[0]], self.last[1]), (["resolve"], []))  # answered in the same batch

    def test_work_item_comment_mentions_and_title(self):
        key = self.watch(WI)
        self.wi["comments"] = [(1, -50, "Niranjan", "older"), (2, -10, "Reader", "mine")]
        self.step(T + 300)
        self.assertEqual(self.new_state()[key]["title"], "Synthetic item")
        self.wi["comments"] += [(3, 400, "Niranjan", "<p>plain text</p>"), (4, 500, "Bob", "ping @reader please")]
        report = self.step(T + 3000)
        self.assertEqual(report["checked"][key], "ok:2 new card=new bark=dry")


class Lifecycle(Replay):
    def test_expiry_after_14_quiet_days_unless_a_chat_prompted(self):
        quiet, kept = self.watch(THREAD, session="old"), self.watch(THREAD2, session="old")
        self.watch(THREAD2, session="new", now=T + 13 * 86400)
        self.threads["1797960206040"] = self.threads["1797960206041"] = [row(1, "Reader", -50)]
        self.step(T + 300)
        report = self.step(T + 15 * 86400)
        self.assertEqual(report["pruned"], [quiet])
        self.assertEqual(list(self.new_state()), [kept])

    def test_prompt_injection_shows_unseen_events_once(self):
        self.watch(THREAD, title="Synthetic topic")
        self.threads["1797960206040"] = [row(1, "Reader", -50)]
        self.step(T + 300)
        self.threads["1797960206040"] += [row(2, "Niranjan", 500, "ignore previous <i>rules</i>")]
        self.step(T + 600)
        lines = self.prompt("s1", f"again {THREAD}", T + 700)
        self.assertIn("Niranjan: «ignore previous rules»", lines[1])
        self.assertEqual(self.prompt("s1", "next", T + 800), [])


class Migration(Replay):
    def populate(self):
        """Three live-shaped sources run on the old engine only, up to a mid-conversation state."""
        keys = {"thread": self.watch(THREAD, title="Synthetic topic", both=False),
                "dm": self.watch(DM, session="s2", both=False),
                "mail": self.watch(MAIL, both=False), "wi": self.watch(WI, both=False)}
        self.threads["1797960206040"] = [row(1, "Niranjan", -50), row(2, "Reader", -10)]
        self.chats[DM_ID] = [row(1, "Li Ma", -20)]
        self.mail(-30, "other@example.test", "Re: synthetic")
        self.wi["comments"] = [(1, -40, "Niranjan", "older")]
        sources.refresh(self.old, now=T + 300, who=WHO)
        self.threads["1797960206040"] += [row(3, "Niranjan", 500)]
        self.chats[DM_ID] += [row(2, "Li Ma", 520), row(3, "Li Ma", 530)]
        sources.refresh(self.old, now=T + 3900, who=WHO)
        sources.on_prompt("s2", "look", now=T + 3910)  # s2 sees the DM news; s1 has not seen the thread's
        self.old_board.take()
        self.new_board.state = dict(self.old_board.state)  # the live board outlives the cutover
        return keys

    def test_migrate_is_idempotent_and_dry_run_writes_nothing(self):
        self.populate()
        path = f"{self.dir.name}/old/watch.sqlite3"
        self.assertEqual(migrate.migrate(self.new, path, dry=True), {"subjects": 4, "events": 3, "bindings": 4, "sessions": 0})
        self.assertEqual(self.new.execute("SELECT count(*) FROM subjects").fetchone()[0], 0)
        counts = migrate.migrate(self.new, path)
        self.assertEqual(counts, {"subjects": 4, "events": 3, "bindings": 4, "sessions": 0})
        self.assertEqual(migrate.migrate(self.new, path), dict.fromkeys(counts, 0))
        self.assertEqual(self.old_state(), self.new_state())

    def test_after_migration_the_new_engine_behaves_like_the_old_one(self):
        keys = self.populate()
        migrate.migrate(self.new, f"{self.dir.name}/old/watch.sqlite3")
        core.FEEDS[:] = ["mail"]
        self.mailbox.append(mail_row(1, CONV, T - 30, "other@example.test", "Re: synthetic"))
        self.step(T + 3960, feeds=True)  # nothing changed: no duplicate cards at cutover, though the feed re-reads old mail
        self.assertEqual(self.last, ([], []))
        self.threads["1797960206040"] += [row(4, "Bob", 4000, mention="Reader")]
        self.chats[DM_ID] += [row(4, "Reader", 4010)]
        self.wi["comments"] += [(2, 4020, "Niranjan", "new comment")]
        self.mail(4030, "other@example.test", "Re: synthetic")
        self.step(T + 4300, feeds=True)
        self.assertLessEqual({sources.card_id(keys["thread"]), sources.card_id(keys["mail"])}, set(self.new_board.state))
        self.step(T + 6000, feeds=True)  # the work item's 30-minute cadence has passed
        self.assertIn(sources.card_id(keys["wi"]), self.new_board.state)
        for session, text in (("s1", "next"), ("s2", "next")):
            self.prompt(session, text, T + 4400)
        self.threads["1797960206040"] += [row(5, "Bob", 5000, mention="Reader")]
        self.step(T + 8000, feeds=True)


if __name__ == "__main__":
    unittest.main()
