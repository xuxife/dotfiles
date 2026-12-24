"""Offline intake replay; no amcp, registry, real state or clock required."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import intake as i
sys.path.pop(0)


NOW = 1800000000
TEAM = "12345678-1234-1234-1234-123456789abc"
CHANNEL = "19:abcdef@thread.skype"
CHAT = "19:abcdef@thread.v2"
GRAPH = "https://graph.microsoft.com/v1.0/"
CONFIG = {"channels": {"aks-dev-infra": {"teamId": TEAM, "channelId": CHANNEL}},
          "me": {"displayNames": ["Reader"]}}
CANARY = "Synthetic untrusted text"


def message(ref, seconds, tagged=False, mine=False):
    tag = "<at id='0'>Reader</at>" if tagged else "Reader"
    return {"id": ref, "createdDateTime": i.utc(NOW + seconds),
            "from": {"displayName": "Reader" if mine else "Another"},
            "body": {"content": tag + CANARY}}


def envelope(key, rows, path=None):
    link = GRAPH + path + "?$skip=1" if path else None
    page = {"hasMoreResults": bool(link), "nextLink": link}
    if key == "value":
        raw = {key: rows}
        if link:
            raw["@odata.nextLink"] = link
        page["rawResponse"] = json.dumps(raw)
    else:
        page[key] = rows
    return page


def letter(ref, seconds=-10):
    return {"id": ref * 32, "conversationId": "C" * 32,
            "receivedDateTime": i.utc(NOW + seconds), "subject": CANARY}


def search_page(row, more):
    hits = {"hits": [{"resource": row, "summary": CANARY}],
            "moreResultsAvailable": more, "total": 2}
    return {"rawResponse": json.dumps({"value": [{"hitsContainers": [hits]}]})}


class Fixture:
    answered = False
    late = False

    def __call__(self, server, tool, args):
        again = "nextLink" in args
        if tool == "SearchMessagesQueryParameters":
            if not again:
                return envelope("value", [letter("A")], "me/messages")
            return envelope("value", [letter("B", -100) if self.late else letter("A")])
        if tool == "ListChannelMessages":
            if again:
                return envelope("messages", [message("1", -4 * i.DAY, True)])
            return envelope("messages", [message("6", -5000)],
                            f"teams/{TEAM}/channels/{CHANNEL}/messages")
        if tool == "ListChannelMessageReplies":
            if args["messageId"] == "6":
                return envelope("replies", [])
            if not again:
                return envelope("replies", [message("2", -200, True)],
                                f"teams/{TEAM}/channels/{CHANNEL}/messages/1/replies")
            return envelope("replies", [message("3", -20, mine=self.answered)])
        if tool == "SearchTeamMessagesQueryParameters":
            if args["from"] == 0:
                return search_page(dict(message("2", -200), chatId=CHANNEL,
                                        channelIdentity=CONFIG["channels"]["aks-dev-infra"]), True)
            return search_page(dict(message("5", -30), chatId=CHAT), False)
        if tool == "GetChatMessage":
            return message("5", -30, tagged=True)
        raise AssertionError(tool)


class IntakeTest(unittest.TestCase):
    def setUp(self):
        self.db = i.connect()
        self.addCleanup(self.db.close)
        self.fixture = Fixture()
        registry = patch.object(i, "REGISTRY")
        registry.start().read_text.return_value = json.dumps(CONFIG)
        self.addCleanup(registry.stop)

    def progress(self, source):
        return self.db.execute("SELECT checkpoint, health FROM progress WHERE source=?",
                               (source,)).fetchone()

    def test_late_duplicate_and_shared_channel_search_hit(self):
        i.scan(self.db, NOW, self.fixture)
        self.assertEqual(i.status(self.db), {"events": 5, "threads": 3,
                                            "through": dict.fromkeys(i.SOURCES, i.utc(NOW)),
                                            "sources": dict.fromkeys(i.SOURCES, "ok")})
        self.fixture.late = True
        i.scan(self.db, NOW + 1, self.fixture)
        self.assertEqual(i.status(self.db)["events"], 6)
        self.assertEqual(self.db.execute(
            "SELECT events, latest FROM queue WHERE service='mail'").fetchone(), (2, NOW - 10))
        self.assertEqual(self.db.execute(
            "SELECT team, space, root, events, self_replied FROM queue WHERE root='1'").fetchone(),
            (TEAM, CHANNEL, "1", 3, 0))
        # Only the feed keeps mail subjects; Teams bodies are never stored.
        self.assertNotIn(CANARY, "".join(x for x in self.db.iterdump() if '"feed"' not in x))
        self.assertEqual(self.db.execute(
            "SELECT service, kind, subject FROM feed ORDER BY cursor").fetchall(),
            [("mail", "other", CANARY)] + [("teams", "mention", None)] * 3
            + [("mail", "other", CANARY)])

    def test_reply_to_old_root_not_name_match_or_stale_answer(self):
        self.fixture.answered = True
        i.scan(self.db, NOW, self.fixture)
        query = "SELECT last_tag, self_replied FROM queue WHERE root='1'"
        self.assertEqual(self.db.execute(query).fetchone(), (NOW - 200, 1))

        def bumped(server, tool, args):
            page = self.fixture(server, tool, args)
            if tool == "ListChannelMessageReplies" and "nextLink" in args:
                page["replies"].append(message("7", 1, True))
            return page

        i.scan(self.db, NOW + 5, bumped)
        self.assertEqual(self.db.execute(query).fetchone(), (NOW + 1, 0))

    def test_upgrade_backfills_mail_screen_once_without_changing_other_checkpoints(self):
        i.scan(self.db, NOW, self.fixture)
        with self.db:
            self.db.execute("DELETE FROM mail_screen")
        queries = []

        def read(server, tool, args):
            if "queryParameters" in args:
                queries.append(args["queryParameters"])
            return self.fixture(server, tool, args)

        i.scan(self.db, NOW+5, read, sources=("mail",))
        i.scan(self.db, NOW+10, read, sources=("mail",))
        self.assertIn(i.utc(NOW-3600), queries[0])
        self.assertIn(i.utc(NOW+5-i.OVERLAP), queries[1])
        self.assertEqual(self.progress("teams-channel")[0], NOW)
        self.assertEqual(i.status(self.db)["events"], 5)

    def test_partial_second_page_never_commits_or_skips_failed_window(self):
        def fail(server, tool, args):
            if server == "mail" and "nextLink" in args:
                raise i.Degraded("auth")
            return self.fixture(server, tool, args)

        i.scan(self.db, NOW, fail)
        self.assertEqual(self.progress("mail"), (None, "auth"))
        self.assertEqual(self.progress("teams-channel"), (NOW, "ok"))
        self.assertFalse(self.db.execute("SELECT 1 FROM events WHERE service='mail'").fetchone())
        i.scan(self.db, NOW + i.DAY, self.fixture)
        self.assertEqual(self.progress("mail"), (NOW + 3600, "backlog"))

    def test_retry_only_transient_reads_without_replaying_other_pages(self):
        for reason, succeeds, expected in (("failed", True, 2), ("timeout", False, 3),
                                            ("throttled", True, 2), ("auth", False, 1)):
            calls = []

            def flaky(server, tool, args):
                if tool == "ListChannelMessageReplies" and "nextLink" in args:
                    calls.append(args.copy())
                    if len(calls) == 1 or not succeeds:
                        raise i.Degraded(reason)
                return self.fixture(server, tool, args)

            with self.subTest(reason=reason), patch.object(i.time, "sleep") as delay:
                if succeeds:
                    self.assertEqual(len(list(i.collect("teams-channel", NOW - 900, NOW, flaky))), 3)
                else:
                    with self.assertRaisesRegex(i.Degraded, reason):
                        list(i.collect("teams-channel", NOW - 900, NOW, flaky))
                self.assertEqual(calls, [calls[0]] * expected)
                if reason == "throttled":
                    delay.assert_called_once_with(60)

    def test_upstream_timeout_does_not_look_like_an_empty_reply_page(self):
        failure = subprocess.CompletedProcess([], 1, b'{"isError":true,"content":[{"text":"HTTP timeout"}]}', b"")
        with patch.object(i.subprocess, "run", return_value=failure):
            with self.assertRaisesRegex(i.Degraded, "timeout"):
                i.amcp("teams", "ListChannelMessageReplies", {})

    def test_fail_closed_on_missing_replies_bad_ids_and_paging(self):
        i.scan(self.db, NOW, self.fixture)
        for bad in ({"skipped": 1}, {"isPartial": True}, {"status": "failed"},
                    {"hasMoreResults": True}, {"replies": [{}]},
                    {"replies": [message(CANARY, -5)]},
                    {"nextLink": "https://invalid.invalid", "hasMoreResults": True}):
            with self.subTest(fields=list(bad)):
                def broken(server, tool, args):
                    page = self.fixture(server, tool, args)
                    if tool == "ListChannelMessageReplies" and "nextLink" in args:
                        page.update(bad)
                    return page

                i.scan(self.db, NOW + 50, broken)
                self.assertEqual(self.progress("teams-channel")[0], NOW)
                self.assertNotEqual(self.progress("teams-channel")[1], "ok")
                self.assertEqual(self.progress("mail")[0], NOW + 50)

    def test_auth_text_is_not_propagated(self):
        failure = subprocess.CompletedProcess([], 1, b"", b"403 consent " + CANARY.encode())
        with patch.object(i.subprocess, "run", return_value=failure):
            i.scan(self.db, NOW)
        self.assertEqual(i.status(self.db)["sources"], dict.fromkeys(i.SOURCES, "auth"))
        self.assertNotIn(CANARY, "".join(self.db.iterdump()))

    def test_search_zero_hits_is_distinct_from_truncation(self):
        container = {"moreResultsAvailable": False, "total": 0}

        def empty(server, tool, args):
            if tool == "SearchTeamMessagesQueryParameters":
                return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}
            return self.fixture(server, tool, args)

        i.scan(self.db, NOW, empty)
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        container["total"] = 1
        i.scan(self.db, NOW + 5, empty)
        self.assertEqual(self.progress("teams-mentions"), (NOW, "malformed"))
        self.assertEqual(self.progress("teams-channel"), (NOW + 5, "ok"))

    def test_search_never_promotes_a_plain_name_or_summary(self):
        def plain(server, tool, args):
            if tool == "GetChatMessage":
                return message("5", -30)
            return self.fixture(server, tool, args)

        i.scan(self.db, NOW, plain)
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        self.assertFalse(self.db.execute("SELECT 1 FROM queue WHERE space=?", (CHAT,)).fetchone())

    def test_stalled_search_splits_without_losing_hits_or_reading_personal_notes(self):
        chat = dict(message("5", -30), chatId=CHAT)
        notes = dict(message("6", -2000), chatId="48:notes")
        calls = []

        def read(server, tool, args):
            if tool != "SearchTeamMessagesQueryParameters":
                calls.append(args["chatId"])
                return self.fixture(server, tool, args)
            query = args["queryString"]
            if query.endswith(i.utc(NOW-1800)):
                rows, more, total = [notes], False, 1
            elif "sent>=" + i.utc(NOW-1800) in query:
                rows, more, total = ([] if omit else [chat]), False, int(not omit)
            else:
                rows, more, total = ([] if args["from"] else [notes, chat]), True, 3
            container = {"hits": [{"resource": row} for row in rows],
                         "moreResultsAvailable": more, "total": total}
            if args["from"] and omit:
                del container["hits"]
                container["total"] = 0
                container["moreResultsAvailable"] = False
            return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}

        omit = True
        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        self.assertEqual(calls, [CHAT])
        self.assertEqual(i.status(self.db)["events"], 1)

    def test_late_created_hits_are_verified_once_not_malformed(self):
        calls = []

        def read(server, tool, args):
            if tool == "SearchTeamMessagesQueryParameters":
                # Search matched on sent time; createdDateTime is after the window.
                hits = [dict(message(ref, 900), chatId=CHAT) for ref in ("5", "8")]
                container = {"hits": [{"resource": row} for row in hits],
                             "moreResultsAvailable": False, "total": 2}
                return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}
            calls.append(args["messageId"])
            return message(args["messageId"], 900, tagged=args["messageId"] == "5")

        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        i.scan(self.db, NOW + 300, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW + 300, "ok"))
        self.assertEqual(sorted(calls), ["5", "8"])
        self.assertEqual(self.db.execute("SELECT ref FROM events").fetchall(), [("5",)])

    def test_busy_chat_hits_are_verified_from_one_listing(self):
        calls = []

        def read(server, tool, args):
            calls.append(tool)
            if tool == "SearchTeamMessagesQueryParameters":
                hits = [dict(message(ref, 100), chatId=CHAT) for ref in ("5", "6", "7")]
                container = {"hits": [{"resource": row} for row in hits],
                             "moreResultsAvailable": False, "total": 3}
                return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}
            self.assertEqual((tool, args), ("ListChatMessages", {"chatId": CHAT, "top": 20}))
            rows = [message("9", 200), message("7", 100), message("6", 100, tagged=True),
                    message("5", 100), message("4", -100)]
            return {"messages": rows, "hasMoreResults": True,
                    "nextLink": f"https://graph.microsoft.com/v1.0/chats/{CHAT}/messages?x=1"}

        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        self.assertEqual(calls, ["SearchTeamMessagesQueryParameters", "ListChatMessages"])
        self.assertEqual(self.db.execute("SELECT ref FROM events").fetchall(), [("6",)])
        self.assertEqual({r for r, in self.db.execute("SELECT ref FROM checked")},
                         {"4", "5", "7", "9"})

    def test_settled_backlog_windows_skip_the_overlap(self):
        queries = []

        def read(server, tool, args):
            queries.append(args["queryString"])
            container = {"hits": [], "moreResultsAvailable": False, "total": 0}
            return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}

        self.db.execute("INSERT INTO span VALUES ('teams-mentions', 1200)")
        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW - 2400, "backlog"))
        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertIn("sent>=" + i.utc(NOW - 2400), queries[-1])
        i.scan(self.db, NOW, read, sources=("teams-mentions",))
        self.assertEqual(self.progress("teams-mentions"), (NOW, "ok"))
        i.scan(self.db, NOW + 60, read, sources=("teams-mentions",))
        self.assertIn("sent>=" + i.utc(NOW - i.OVERLAP), queries[-1])

    def test_sql_abort_between_events_and_checkpoint_rolls_back(self):
        self.db.executescript("""
            CREATE TRIGGER fail_checkpoint BEFORE UPDATE OF checkpoint ON progress
            WHEN NEW.source='mail' BEGIN SELECT raise(ABORT, 'abort'); END;
        """)
        i.scan(self.db, NOW, self.fixture)
        self.assertIsNone(self.progress("mail")[0])
        self.assertFalse(self.db.execute("SELECT 1 FROM events WHERE service='mail'").fetchone())
        self.assertEqual(self.progress("teams-channel"), (NOW, "ok"))
        self.db.execute("DROP TRIGGER fail_checkpoint")
        i.scan(self.db, NOW + 10, self.fixture)
        self.assertEqual(i.status(self.db)["events"], 5)

    def test_interrupted_scan_reopens_private_state_and_retries(self):
        folder = Path(__file__).parent / ("intake-" + uuid.uuid4().hex)
        self.addCleanup(shutil.rmtree, folder)
        path = folder / "store"
        db = i.connect(path)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)

        def interrupted(server, tool, args):
            if tool == "ListChannelMessageReplies":
                raise KeyboardInterrupt()
            return self.fixture(server, tool, args)

        with self.assertRaises(KeyboardInterrupt):
            i.scan(db, NOW, interrupted)
        db.close()
        db = i.connect(path)
        self.addCleanup(db.close)
        self.assertEqual(i.status(db)["events"], 1)
        self.assertEqual(i.status(db)["sources"]["teams-channel"], "interrupted")
        i.scan(db, NOW + 10, self.fixture, sources=("teams-channel", "teams-mentions"))
        self.assertEqual(i.status(db)["through"], {"mail": i.utc(NOW), "teams-channel": i.utc(NOW + 10),
                                                  "teams-mentions": i.utc(NOW + 10)})
        self.assertEqual(i.status(db)["events"], 5)


if __name__ == "__main__":
    unittest.main()
