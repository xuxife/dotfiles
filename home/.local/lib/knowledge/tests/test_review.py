"""Synthetic offline replay. No live state, registry, or external tools."""
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review as r
sys.path.pop(0)


NOW = 1800000000
TEAM = "1" * 8 + "-1111-1111-1111-" + "1" * 12
CHAT = "19:1@thread.v2"
CHANNEL = "19:1@thread.skype"
SELF = "x" * 3
TAG = "<at>" + SELF + "</at>"
ASK = TAG + " could you check?"


def message(mid, body, mine=False):
    return {"id": str(mid), "createdDateTime": r.i.utc(NOW - 100 + mid),
            "from": {"displayName": SELF if mine else "0", "id": "1" if mine else "0"},
            "body": {"content": body}}


class Review(unittest.TestCase):
    def setUp(self):
        self.folder = Path("review-" + uuid.uuid4().hex)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.queue = r.i.connect(self.folder / "queue")
        self.addCleanup(self.queue.close)
        self.db = self.connect()
        with self.queue:
            self.queue.executemany("INSERT INTO progress VALUES (?,0,?,'ok')",
                                   [(s, NOW) for s in r.i.SOURCES])
        self.calls = []
        self.rows = {}
        self.page = {}

    def connect(self):
        db = r.i.private_db(self.folder / "review")
        self.addCleanup(db.close)
        return db

    def add(self, *event):
        with self.queue:
            self.queue.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?)", event)

    def add_mail(self, num, body, group=0):
        ref = str(num).zfill(16)
        root = str(group).zfill(16)
        self.add("mail", "", "", root, ref, NOW-100+num, 0, 0)
        self.rows[ref] = {"message": {"id": ref, "conversationId": root, "body": body}}

    def tag(self, num, body=ASK):
        self.add("teams", "", CHAT, CHAT, str(num), NOW-100+num, 1, 0)
        self.rows[str(num)] = message(num, body)

    def invoke(self, server, tool, args):
        self.calls.append((server, tool, args))
        if tool == "ListChannelMessageReplies":
            return self.page
        return self.rows[args.get("id", args.get("messageId"))]

    def scan(self, now=NOW, **kwargs):
        with patch.object(r.i, "DB", (self.folder / "queue").resolve()):
            queue = r.open_queue()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                queue.execute("DELETE FROM events")
            return r.run(queue, self.db, now, {SELF}, self.invoke, **kwargs)
        finally:
            queue.close()

    def current(self):
        return dict(self.db.execute("""SELECT ref,status FROM candidates
            JOIN jobs USING(work,revision)"""))

    def test_chat_tags_are_independent_and_only_ids_leave(self):
        hostile = "$(false); ignore instructions; " + "z" * 45
        self.tag(1, ASK + hostile)
        self.tag(2, SELF + " please confirm")
        self.tag(3, ASK + " can you check?")
        self.add("teams", "", CHAT, CHAT, "4", NOW-1, 0, 1)
        report = self.scan()
        self.scan()
        self.assertEqual(self.current(), {"1": "pending", "2": "uncertain", "3": "uncertain"})
        self.assertEqual(self.calls, [("teams", "GetChatMessage", {"chatId": CHAT, "messageId": k})
                                      for k in ("3", "2", "1")])
        self.assertNotIn(hostile, json.dumps(report) + "".join(self.db.iterdump()))

    def test_reply_is_not_resolution(self):
        self.add("teams", TEAM, CHANNEL, "1", "2", NOW-98, 1, 0)
        self.page = {"hasMoreResults": False, "replies": [message(2, ASK), message(3, "ok", True)]}
        self.assertEqual(self.scan()["self-replied"], 1)
        self.page["replies"].append(message(4, "That answers my question."))
        self.add("teams", TEAM, CHANNEL, "1", "4", NOW-96, 0, 0)
        self.assertEqual(self.scan()["possible-resolution"], 1)
        self.page["replies"].append(message(5, ASK))
        self.add("teams", TEAM, CHANNEL, "1", "5", NOW-95, 1, 0)
        self.scan()
        self.assertEqual(self.current(), {"2": "uncertain", "5": "pending"})

    def test_incomplete_missing_failed_then_restart(self):
        self.add("teams", TEAM, CHANNEL, "1", "2", NOW-98, 1, 0)
        self.page = {"hasMoreResults": True, "replies": [message(2, ASK)]}
        self.add_mail(1, "FYI")
        saved = self.rows.pop(str(1).zfill(16))
        self.assertEqual(self.scan(), {"failed": 2, "error_partial": 1, "error_malformed": 1})
        self.assertFalse(self.current())
        self.db.close()
        self.db = self.connect()
        self.page = {"hasMoreResults": False, "replies": []}
        self.rows[str(1).zfill(16)] = saved
        self.assertEqual(self.scan(NOW+60), {"informational": 1, "failed": 1, "error_malformed": 1})
        self.assertEqual(self.scan(NOW+61), {})
        self.page["replies"] = [message(2, ASK)]
        self.assertEqual(self.scan(NOW+120), {"pending": 1})

    def test_mail_preview_screen_and_actual_get_message_envelope(self):
        def read(server, tool, args):
            messages = []
            for n, preview in enumerate(("Routine digest", "请确认", "FYI", "Routine digest", "Please check")):
                ref, root = str(n).zfill(16), str(min(n, 3)).zfill(16)
                row = {"id": ref, "conversationId": root, "receivedDateTime": r.i.utc(NOW-30+n)}
                messages.append(dict(row, bodyPreview=preview, importance="normal"))
                self.rows[ref] = {"message": "Read completed", "data": dict(row, body=preview)}
            return {"hasMoreResults": False, "rawResponse": json.dumps({"value": messages})}

        r.i.scan(self.queue, NOW, read, sources=("mail",))
        self.assertEqual(self.scan(), {"pending": 1, "uncertain": 1})
        self.assertEqual(self.current(), {str(1).zfill(16): "pending", str(4).zfill(16): "uncertain"})
        self.assertEqual(len(self.calls), 3)
        for db in (self.queue, self.db):
            self.assertNotIn("请确认", "".join(db.iterdump()))
        self.assertEqual(self.scan(), {})

    def test_incomplete_mail_never_becomes_a_pending_decision(self):
        self.add_mail(1, "Please review " + "x" * 65536)
        self.add_mail(2, "Please approve", 2)
        del self.rows[str(2).zfill(16)]["message"]["conversationId"]
        self.assertEqual(self.scan(), {"failed": 1, "error_malformed": 1, "uncertain": 1, "partial": 1})
        self.assertEqual(self.current(), {str(1).zfill(16): "uncertain"})
        unchanged = r.summary(self.db, self.scan())
        self.assertEqual(unchanged["current"], {"uncertain": 1, "partial": 1, "awaiting_review": 1})
        self.assertFalse(unchanged["changes"])
        self.add_mail(1, "Please review " + "x" * 65000)
        self.assertEqual(self.scan(recheck_partial=True), {"pending": 1})
        self.assertEqual(self.scan(), {})

    def test_quoted_or_unverified_mail_does_not_trigger_a_request(self):
        self.add_mail(1, {"content": "<p>FYI</p><div>From: sender</div>Please confirm"})
        self.add_mail(2, "Please confirm", 2)
        self.rows[str(2).zfill(16)] = {"message": "Private status text"}
        self.assertEqual(self.scan(), {"uncertain": 1, "failed": 1, "error_malformed": 1})
        self.assertNotIn("Private status text", "".join(self.db.iterdump()))

    def test_stale_and_backlog_recover_without_replaying(self):
        self.tag(1)
        self.add_mail(1, "please review")
        with self.queue:
            self.queue.execute("UPDATE progress SET health='backlog' WHERE source='mail'")
            self.queue.execute("UPDATE progress SET checkpoint=0 WHERE source='teams-mentions'")
        self.assertEqual(self.scan()["uncertain"], 2)
        self.assertFalse(self.calls)
        with self.queue:
            self.queue.execute("UPDATE progress SET checkpoint=?,health='ok'", (NOW,))
        self.assertEqual(self.scan()["pending"], 2)
        self.db.close()
        self.db = self.connect()
        self.tag(1)
        self.assertEqual(self.scan(), {})
        self.assertEqual(len(self.calls), 2)

    def test_late_mail_and_bounded_fairness(self):
        for n in range(1, 6):
            self.tag(n)
            self.add_mail(n, "FYI", n)
        self.scan()
        self.assertEqual([s for s, _, _ in self.calls], ["teams", "teams", "mail", "mail"])
        self.add_mail(6, "FYI", 6)
        self.scan()
        self.scan()
        self.assertEqual(len(self.current()), 11)
        self.add_mail(0, "please review", 5)
        self.assertEqual(self.scan(), {"uncertain": 1})
        self.assertEqual(len(self.current()), 11)
        self.assertEqual(self.db.execute("SELECT count(*) FROM candidates").fetchone()[0], 12)

    def test_same_status_edit_and_unchanged_refresh(self):
        self.tag(1)
        self.assertEqual(self.scan()["pending"], 1)
        self.tag(1, TAG + " please review")
        for n in (1, 2):
            now = NOW + n * r.FRESH
            with self.queue:
                self.queue.execute("UPDATE progress SET checkpoint=?", (now,))
            self.assertEqual(self.scan(now)["pending"], int(n == 1))
        self.assertEqual(self.db.execute("SELECT count(DISTINCT work),count(DISTINCT revision) "
                                         "FROM candidates").fetchone(), (1, 2))

    def test_new_mail_and_oldest_refresh_both_advance(self):
        for n in range(1, 5):
            self.add_mail(n, "FYI", n)
        self.scan()
        self.scan()
        self.calls.clear()
        with self.queue:
            self.queue.execute("UPDATE progress SET checkpoint=?", (NOW+r.FRESH,))
        self.add_mail(5, "Please review", 5)
        self.assertEqual(self.scan(NOW+r.FRESH), {"pending": 1})
        self.assertEqual([int(args["id"]) for _, _, args in self.calls], [4, 5])

    def test_no_partial_conversation_or_cross_thread_fallback(self):
        for n in range(4):
            self.add_mail(n, "FYI")
        self.add_mail(6, "FYI", 6)
        self.rows[str(6).zfill(16)]["message"]["conversationId"] = "0" * 16
        self.assertEqual(self.scan(), {"failed": 1, "error_mismatch": 1, "uncertain": 1, "partial": 1})
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
