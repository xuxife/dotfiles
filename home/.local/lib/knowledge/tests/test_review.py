"""Synthetic offline replay. No live state, registry, or external tools."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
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
OWN = "reader@example.test"
ALIAS = "alternate@example.test"
AUTHOR = "writer@example.test"


def message(mid, body, mine=False):
    return {"id": str(mid), "createdDateTime": r.i.utc(NOW - 100 + mid),
            "from": {"displayName": SELF if mine else "0", "id": "1" if mine else "0"},
            "body": {"content": body}}


def person(address):
    return {"emailAddress": {"name": SELF, "address": address}}


def letter(row, body, mine=False):
    sender, to = (OWN, AUTHOR) if mine else (AUTHOR, OWN)
    return {**row, "from": person(sender), "sender": person(sender), "toRecipients": [person(to)],
            "ccRecipients": [], "bccRecipients": [], "isDraft": False, "sentDateTime": row["receivedDateTime"],
            "internetMessageId": f"<{row['id']}@example.test>",
            "body": body if isinstance(body, dict) else {"contentType": "text", "content": body}}


def projection(*rows):
    return {"hasMoreResults": False, "rawResponse": json.dumps({"value": rows})}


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
        self.mail_reads = []
        self.rows = {}
        self.page = {}
        self.profile = {"mail": OWN, "proxyAddresses": ["SMTP:" + OWN, "smtp:" + ALIAS]}

    def connect(self):
        db = r.i.private_db(self.folder / "review")
        self.addCleanup(db.close)
        return db

    def add(self, *event):
        with self.queue:
            self.queue.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?)", event)

    def add_mail(self, num, body, group=0, mine=False):
        ref = str(num).zfill(16)
        root = str(group).zfill(16)
        self.add("mail", "", "", root, ref, NOW-100+num, 0, 0)
        row = letter({"id": ref, "conversationId": root,
                      "receivedDateTime": r.i.utc(NOW-100+num)}, body, mine)
        self.rows[ref] = row
        return row

    def tag(self, num, body=ASK):
        self.add("teams", "", CHAT, CHAT, str(num), NOW-100+num, 1, 0)
        self.rows[str(num)] = message(num, body)

    def invoke(self, server, tool, args):
        self.calls.append((server, tool, args))
        if tool == "GetMyDetails":
            if isinstance(self.profile, Exception):
                raise self.profile
            return self.profile
        if tool == "ListChannelMessageReplies":
            return self.page
        if tool == "SearchMessagesQueryParameters":
            query = args["queryParameters"]
            start = r.i.timestamp(query.split("receivedDateTime ge ")[1].split()[0])
            end = r.i.timestamp(query.split("receivedDateTime lt ")[1].split()[0])
            self.assertEqual(end - start, 1)
            refs = self.queue.execute("""SELECT ref FROM events WHERE service='mail'
                AND occurred>=? AND occurred<?""", (start, end)).fetchall()
            self.mail_reads.extend(ref for ref, in refs)
            return projection(*(self.rows[ref] for ref, in refs))
        return self.rows[args["messageId"]]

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

    def test_mail_preview_screen_and_graph_projection(self):
        def read(server, tool, args):
            messages = []
            for n, preview in enumerate(("Routine digest", "请确认", "FYI", "Routine digest", "Please check")):
                ref, root = str(n).zfill(16), str(min(n, 3)).zfill(16)
                row = {"id": ref, "conversationId": root, "receivedDateTime": r.i.utc(NOW-30+n)}
                messages.append(dict(row, bodyPreview=preview, importance="normal"))
                self.rows[ref] = letter(row, preview)
            return {"hasMoreResults": False, "rawResponse": json.dumps({"value": messages})}

        r.i.scan(self.queue, NOW, read, sources=("mail",))
        self.assertEqual(self.scan(), {"pending": 1, "uncertain": 1})
        self.assertEqual(self.current(), {str(1).zfill(16): "pending", str(4).zfill(16): "uncertain"})
        self.assertEqual(len(self.mail_reads), 3)
        for db in (self.queue, self.db):
            self.assertNotIn("请确认", "".join(db.iterdump()))
        self.assertEqual(self.scan(), {})

    def test_mail_only_a_verified_direct_ask_is_pending(self):
        group = person("group@example.test")
        cases = [
            ({}, "pending"),
            ({"toRecipients": [person(ALIAS.upper())]}, "pending"),
            ({"toRecipients": [group]}, "uncertain"),
            ({"toRecipients": [group], "ccRecipients": [person(OWN)]}, "uncertain"),
            ({"toRecipients": [person(OWN), group]}, "uncertain"),
            ({"ccRecipients": [group]}, "uncertain"),
            ({"bccRecipients": [group]}, "uncertain"),
            ({"internetMessageHeaders": [{"name": "List-Id", "value": "list.example.test"}]}, "uncertain"),
            ({"sender": person(ALIAS), "from": person(ALIAS)}, "uncertain"),
            ({"sender": person(OWN)}, "uncertain"),
            ({"sender": {"emailAddress": {"name": AUTHOR}}}, "uncertain"),
            ({"toRecipients": [person(OWN + ", " + AUTHOR)]}, "uncertain"),
            ({"ccRecipients": None}, "uncertain"),
            ({"sentDateTime": r.i.utc(NOW+1)}, "uncertain"),
            ({"isDraft": True}, "uncertain"),
            ({"@odata.type": "#microsoft.graph.eventMessage"}, "uncertain"),
            ({"body": "On Wednesday someone wrote:\nPlease check"}, "uncertain"),
            ({"body": 'She said "Please check"'}, "uncertain"),
            ({"body": {"contentType": "html", "content": "<blockquote>Please confirm</blockquote>"}},
             "uncertain"),
        ]
        expected = {}
        for n, (fields, status) in enumerate(cases, 1):
            row = self.add_mail(n, "Please check the private draft", n)
            row.update(fields)
            expected[row["id"]] = status
        for _ in range(0, len(cases), 2):
            self.scan()
        self.assertEqual(self.current(), expected)
        self.assertEqual(self.db.execute("""SELECT DISTINCT evidence,coverage FROM candidates
            WHERE status='pending'""").fetchall(), [("direct-ask", "ingested")])
        output = (json.dumps(r.summary(self.db, self.scan())) + json.dumps(self.calls)
                  + "".join(self.db.iterdump()) + "".join(self.queue.iterdump()))
        for private in ("example.test", "private draft", "On Wednesday"):
            self.assertNotIn(private, output)

    def test_mail_no_profile_guess_or_auth_retry(self):
        self.add_mail(1, "Please check", 1)
        self.add_mail(2, "Please confirm", 2)
        for profile in (r.i.Degraded("auth"), {"displayName": SELF, "userPrincipalName": OWN},
                        {"mail": OWN, "proxyAddresses": ["SMTP:" + AUTHOR, "smtp:" + OWN]},
                        dict(self.profile, partial=True)):
            self.profile = profile
            self.calls.clear()
            changes = self.scan(recheck_partial=True)
            if isinstance(profile, r.i.Degraded):
                self.assertEqual(changes["profile_auth"], 1)
            self.assertEqual(r.summary(self.db, {})["current"], {"uncertain": 2, "partial": 2})
            self.assertEqual([call for call in self.calls if call[1] == "GetMyDetails"],
                             [("m365-user", "GetMyDetails", {"select": "mail,proxyAddresses"})])
        self.profile = {"data": {"mail": OWN, "proxyAddresses": ["SMTP:" + OWN]}}
        self.assertEqual(self.scan(recheck_partial=True), {"pending": 2})

    def test_live_profile_prefix_is_scoped_to_get_my_details(self):
        text = "Current user profile retrieved successfully.\n" + json.dumps(self.profile)
        output = json.dumps({"content": [{"type": "text", "text": text}]}).encode()
        result = subprocess.CompletedProcess([], 0, output, b"")
        with patch.object(r.i.subprocess, "run", return_value=result):
            self.assertEqual(r.mail_addresses(r.i.amcp, {}), {OWN, ALIAS})
            with self.assertRaises(r.i.Degraded):
                r.i.amcp("mail", "SearchMessagesQueryParameters", {})

    def test_mail_projection_checks_pagination_and_exact_identity_before_using_body(self):
        row = self.add_mail(1, "FYI")
        other = {**row, "id": "x" * 16, "body": "Please review private text"}
        def detail(page):
            return r.mail_detail(lambda *_: page, self.queue, row["conversationId"], row["id"])

        self.assertEqual(detail(projection(other, row)), row)
        for page in (projection(other), projection(row, row), projection(),
                     projection(dict(row, receivedDateTime=r.i.utc(NOW))),
                     projection(dict(row, receivedDateTime=None)),
                     dict(projection(row), hasMoreResults=True),
                     {"hasMoreResults": False, "rawResponse": json.dumps(
                         {"value": [row], "@odata.nextLink": "incomplete"})}):
            with self.assertRaises(r.i.Degraded):
                detail(page)

    def test_mail_reply_needs_a_later_linked_sent_message_not_a_conversation(self):
        def pair(n):
            ask = self.add_mail(2*n, "Please review", n)
            reply = self.add_mail(2*n+1, "Acknowledged", n, mine=True)
            reply["internetMessageHeaders"] = [{"name": "In-Reply-To", "value": ask["internetMessageId"]}]
            return ask, reply

        _, sent = pair(1)
        ask, unrelated = pair(2)
        del unrelated["internetMessageHeaders"]
        unrelated.update(subject="Re: Please review", body="In-Reply-To: " + ask["internetMessageId"])
        pair(3)[1]["internetMessageHeaders"][0]["name"] = "References"
        pair(4)[1]["internetMessageHeaders"][0]["value"] = "<other@example.test>"
        _, duplicate = pair(5)
        duplicate["internetMessageHeaders"] *= 2
        ask, earlier = pair(6)
        earlier["sentDateTime"] = ask["receivedDateTime"]
        pair(7)[1]["isDraft"] = True
        pair(8)[1]["toRecipients"] = [person("someone-else@example.test")]
        pair(9)[1]["sender"] = person(AUTHOR)
        pair(10)[0]["body"] = "> Please confirm"
        del pair(11)[1]["internetMessageId"]
        pair(12)[1]["receivedDateTime"] = r.i.utc(NOW+1)
        pair(13)[1]["internetMessageHeaders"].append({"name": "Auto-Submitted", "value": "auto-replied"})
        for _ in range(7):
            self.scan()
        counts = r.summary(self.db, {})["current"]
        self.assertEqual(counts, {"self-replied": 1, "uncertain": 11, "partial": 1, "awaiting_review": 1})
        self.assertEqual(self.db.execute("""SELECT ref,evidence,coverage FROM candidates
            WHERE status='self-replied'""").fetchall(), [(sent["id"], "reply", "ingested")])
        self.assertNotIn("example.test", "".join(self.db.iterdump()))

    def test_mail_profile_fits_read_budget_even_with_a_full_conversation(self):
        self.tag(1)
        self.tag(2)
        ask = self.add_mail(1, "Please confirm")
        reply = self.add_mail(2, "OK", mine=True)
        reply["internetMessageHeaders"] = [{"name": "in-reply-to", "value": ask["internetMessageId"]}]
        for n in range(3, 6):
            self.add_mail(n, "FYI", 3)
        self.assertEqual(self.scan(), {"pending": 2, "self-replied": 1, "informational": 1})
        self.assertEqual(len(self.calls), 8)

    def test_mail_legacy_pending_unbound_before_bounded_refresh(self):
        self.tag(1)
        self.scan()
        for n in range(1, 4):
            row = self.add_mail(n, "Please check", n)
            del row["isDraft"]
        with self.db:
            for work, item in r.discover(self.queue):
                if item[0] == "mail":
                    self.db.execute("""INSERT INTO jobs(work,service,version,due,revision)
                        VALUES (?,'mail',?,?,'old')""", (work, r.digest(item, True), NOW+r.FRESH))
                    self.db.execute("""INSERT INTO candidates VALUES
                        (?,'old','mail','','',?,?,'pending','explicit','ingested')""",
                                    (work, item[3], item[4][0]))
        self.scan()
        self.assertEqual(r.summary(self.db, {})["current"],
                         {"pending": 1, "uncertain": 2, "partial": 2, "awaiting_review": 1})
        self.assertEqual(self.current()["1"], "pending")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM candidates WHERE revision='old'").fetchone()[0], 3)

    def test_incomplete_mail_never_becomes_a_pending_decision(self):
        self.add_mail(1, "Please review " + "x" * 65536)
        del self.add_mail(2, "Please approve", 2)["conversationId"]
        self.assertEqual(self.scan(), {"failed": 1, "error_malformed": 1, "uncertain": 1, "partial": 1})
        self.assertEqual(self.current(), {str(1).zfill(16): "uncertain"})
        unchanged = r.summary(self.db, self.scan())
        self.assertEqual(unchanged["current"], {"uncertain": 1, "partial": 1, "awaiting_review": 1})
        self.assertFalse(unchanged["changes"])
        self.add_mail(1, "Please review " + "x" * 65000)
        self.assertEqual(self.scan(recheck_partial=True), {"pending": 1})
        self.assertEqual(self.scan(), {})

    def test_quoted_or_unverified_mail_does_not_trigger_a_request(self):
        self.add_mail(1, {"contentType": "html", "content": "<p>FYI</p><div>From: sender</div>Please confirm"})
        row = self.add_mail(2, "Please confirm: Private status text", 2)
        self.rows[row["id"]] = {"message": json.dumps(row)}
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
        self.assertEqual(len(self.calls), 3)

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
        self.assertEqual([int(ref) for ref in self.mail_reads[-2:]], [4, 5])

    def test_stable_assessments_stop_reading_but_new_events_and_explicit_audit_wake_them(self):
        row = self.add_mail(1, "FYI")
        self.tag(2, TAG + " update")
        self.scan()
        row["lastModifiedDateTime"] = r.i.utc(NOW)
        self.assertEqual(self.scan(NOW+r.FRESH), {"informational": 1})
        self.assertEqual(r.summary(self.db, {})["current"],
                         {"dormant": 2, "uncertain": 1, "informational": 1})
        self.db.close()
        self.db = self.connect()
        self.calls.clear()
        later = NOW + 2*r.FRESH
        self.scan(later)
        with self.queue:
            self.queue.execute("UPDATE progress SET checkpoint=?", (later,))
        self.assertFalse(self.scan(later))
        self.assertFalse(self.calls)
        self.add_mail(3, "Please confirm")
        self.assertEqual(self.scan(later), {"uncertain": 1})
        self.assertEqual(r.summary(self.db, {})["current"], {"uncertain": 2, "dormant": 1})
        self.tag(2, ASK)
        self.assertEqual(self.scan(later, recheck_dormant=True), {"pending": 1})
        self.assertEqual(r.summary(self.db, {})["current"], {"uncertain": 1, "pending": 1})

    def test_pending_partial_and_changed_evidence_do_not_go_dormant(self):
        self.add_mail(1, "Please confirm", 1)
        self.add_mail(2, "x" * 65537, 2)
        self.tag(3, TAG + " first")
        self.scan()
        self.tag(3, TAG + " edit")
        self.scan(NOW+r.FRESH)
        self.assertEqual(r.summary(self.db, {})["current"],
                         {"pending": 1, "uncertain": 2, "partial": 1})
        self.calls.clear()
        with self.queue:
            self.queue.execute("UPDATE progress SET checkpoint=?", (NOW+2*r.FRESH,))
        self.scan(NOW+2*r.FRESH)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(r.summary(self.db, {})["current"]["dormant"], 1)

    def test_no_partial_conversation_or_cross_thread_fallback(self):
        for n in range(4):
            self.add_mail(n, "FYI")
        self.add_mail(6, "FYI", 6)["conversationId"] = "0" * 16
        self.assertEqual(self.scan(), {"failed": 1, "error_mismatch": 1, "uncertain": 1, "partial": 1})
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
