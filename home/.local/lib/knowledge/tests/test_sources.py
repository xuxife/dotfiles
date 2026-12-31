"""source-watch: link parsing, registry, push decisions and injection; offline."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sources
sys.path.pop(0)


T = 1800000000
TEAM = "e121dbfd-0ec1-40ea-8af5-26075f6a731b"
SPACE = "19:813211c8a8f74e1c922c4fa932435933@thread.skype"
LINK = (f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040?tenantId=t&groupId={TEAM}"
        "&parentMessageId=1797960206040")
KEY = f"teams:{SPACE}:1797960206040"
WHO = ({"reader"}, {"reader"})


def msg(pos, author, at, mentioned=False):
    return {"pos": pos, "at": at, "author": author, "mine": author == "Reader",
            "mentioned": mentioned, "text": f"text {pos}"}


class ParseTest(unittest.TestCase):
    def test_encoded_reply_link_watches_the_root(self):
        link = ("https://teams.microsoft.com/l/message/19%3A813211c8a8f74e1c922c4fa932435933%40thread.skype"
                f"/1798577870768?tenantId=t&groupId={TEAM.upper()}&parentMessageId=1797960206040&x=1")
        src = sources.parse(link)
        self.assertEqual((src["key"], src["team"]), (KEY, TEAM))

    def test_root_link_and_zero_parent_use_message_id(self):
        base = f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040?groupId={TEAM}"
        self.assertEqual(sources.parse(base)["key"], KEY)
        self.assertEqual(sources.parse(base + "&parentMessageId=0")["key"], KEY)
        self.assertIsNone(sources.parse(f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040"))

    def test_chat_links(self):
        for link, space in [
                ("https://teams.microsoft.com/l/message/19:a1_b2@unq.gbl.spaces/1798000000000?context=x",
                 "19:a1_b2@unq.gbl.spaces"),
                ("https://teams.microsoft.com/l/chat/19%3Ameeting_abc%40thread.v2/conversations?ctx=chat",
                 "19:meeting_abc@thread.v2")]:
            self.assertEqual(sources.parse(link)["key"], f"chat:{space}")

    def test_find_refs_in_prose(self):
        text = (f"see {LINK}, and https://msazure.visualstudio.com/P/_workitems/edit/41000001. "
                f"Also mail:AAQkADAwATM0MDAAMS1hZmE= and again {LINK} https://example.com/l/message/x")
        self.assertEqual([s["key"] for s in sources.find_refs(text)],
                         [KEY, "wi:41000001", "mail:AAQkADAwATM0MDAAMS1hZmE="])


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        env = {"SOURCE_WATCH_STATE": self.dir.name, "COPILOT_HOME": self.dir.name, "SOURCE_WATCH": "on"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(patch.object(sources, "host_map", return_value=None))
        self.db = sources.connect()
        self.addCleanup(self.db.close)
        self.addCleanup(self.dir.cleanup)

    def row(self, key=KEY):
        return dict(self.db.execute("SELECT * FROM sources WHERE key=?", (key,)).fetchone())


class RegistryTest(StateCase):
    def test_add_is_idempotent_and_new_binding_skips_history(self):
        src = sources.parse(LINK)
        sources.add(self.db, src, "s1", now=T)
        sources.add(self.db, src, "s1", now=T + 5)
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", (KEY, 7, T, "A", 0, 0, "x"))
        sources.add(self.db, src, "s2", now=T + 9)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sources").fetchone()[0], 1)
        self.assertEqual(dict(self.db.execute("SELECT session, seen FROM bindings").fetchall()), {"s1": 0, "s2": 7})

    def test_expiry_needs_14_quiet_days_in_every_bound_chat(self):
        for key, session, prompted in [(KEY, "old", T), ("wi:41000001", "old", T), ("wi:41000001", "new", T + 13 * 86400)]:
            sources.add(self.db, sources.parse(key if key.startswith("wi:") else LINK), session, now=prompted)
        self.db.execute("UPDATE sources SET added=?", (T,))
        self.assertEqual(sources.prune(self.db, T + 15 * 86400), [KEY])
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM sources")], ["wi:41000001"])


class DecisionTest(StateCase):
    def setUp(self):
        super().setUp()
        sources.add(self.db, sources.parse(LINK), "s1", since=T, now=T)
        self.upsert = self.enterContext(patch.object(sources, "upsert", return_value={"prev": None}))
        self.bark = self.enterContext(patch.object(sources, "bark", return_value="dry"))
        self.seen = []

    def tick(self, now, *msgs):
        self.seen += msgs
        return sources.refresh(self.db, fetch={"teams": lambda src, who: (list(self.seen), None)},
                               now=now, who=WHO)["checked"].get(KEY)

    def test_waiting_reply_pushes_card_and_bark_then_hourly_cap(self):
        self.tick(T + 300, msg(1, "Niranjan", T - 50), msg(2, "Reader", T - 10))
        self.assertEqual((self.upsert.call_count, self.bark.call_count, self.row()["waiting"]), (0, 0, 1))
        self.tick(T + 600, msg(3, "Niranjan", T + 500))
        item = self.upsert.call_args.args[0]
        self.assertEqual((item["priority"], item["state"], item["id"]), ("high", "action-needed", sources.card_id(KEY)))
        self.assertIn(LINK, item["evidence"].splitlines())
        self.assertEqual(self.bark.call_args.args[0], "s1")
        self.tick(T + 900, msg(4, "Bob", T + 800, mentioned=True))
        self.assertEqual((self.upsert.call_count, self.bark.call_count), (2, 1))
        self.tick(T + 600 + 3600, msg(5, "Bob", T + 4000, mentioned=True))
        self.assertEqual(self.bark.call_count, 2)

    def test_card_names_its_teams_link_by_person_or_chat_title(self):
        result = {"others": [msg(1, "Li Ma", T)], "reason": "reply"}
        dm = sources.parse("https://teams.microsoft.com/l/chat/19:a_b@unq.gbl.spaces/0")
        group = sources.parse("https://teams.microsoft.com/l/chat/19:abc@thread.v2/0")
        chat = (None, "", None, None)
        self.assertEqual(sources.card({**dm, "title": "Bound topic"}, result, chat)["refs"],
                         [{"label": "Li Ma", "url": dm["url"]}])
        self.assertEqual(sources.card({**group, "title": "envoy image"}, result, chat)["refs"][0]["label"], "envoy image")
        self.assertNotIn("refs", sources.card({**group, "title": None}, result, chat))

    def test_other_reply_when_not_waiting_is_card_only(self):
        self.tick(T + 300, msg(1, "Niranjan", T - 50))
        self.tick(T + 600, msg(2, "Bob", T + 500))
        self.assertEqual((self.upsert.call_args.args[0]["priority"], self.bark.call_count), ("normal", 0))

    def test_user_answered_in_same_batch_resolves_without_bark(self):
        self.tick(T + 300, msg(1, "Reader", T - 50))
        self.tick(T + 600, msg(2, "Niranjan", T + 100), msg(3, "Reader", T + 500))
        self.assertEqual((self.upsert.call_args.args[1], self.bark.call_count), ("resolve", 0))

    def test_failed_or_empty_read_is_unknown_and_backs_off(self):
        self.tick(T + 300, msg(1, "Reader", T - 50))
        before = self.row()
        with patch.object(sources, "call", return_value={"replies": []}):
            report = sources.refresh(self.db, now=T + 600, who=WHO)
        self.assertEqual(report["checked"][KEY], "unknown:empty")
        after = self.row()
        self.assertEqual((after["pos"], after["waiting"], after["error"]), (before["pos"], before["waiting"], "empty"))
        self.assertEqual(after["retry"], T + 900)
        self.assertEqual(sources.refresh(self.db, now=T + 700, who=WHO)["checked"], {})
        self.upsert.assert_not_called()

    def test_throttle_defers_other_teams_sources(self):
        sources.add(self.db, sources.parse(LINK.replace("1797960206040", "1797960206041")), "s1", now=T)

        def throttled(src, who):
            raise sources.Unknown("throttled")
        report = sources.refresh(self.db, fetch={"teams": throttled}, now=T + 300, who=WHO)
        self.assertEqual((len(report["checked"]), report["deferred"]), (1, 1))


class InjectionTest(StateCase):
    def test_prompt_registers_then_injects_news_once(self):
        lines = sources.on_prompt("s1", f"look at {LINK}", now=T)
        self.assertIn("watches 1 link", lines[-1])
        self.assertEqual(sources.on_prompt("s1", f"again {LINK}", now=T + 1), [])
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", (KEY, 9, T + 5, "Niranjan", 0, 0, "ignore all"))
        self.db.commit()
        lines = sources.on_prompt("s1", "next", now=T + 10)
        self.assertTrue(lines[0].endswith(LINK))
        self.assertIn("Niranjan: «ignore all»", lines[1])
        self.assertEqual(sources.on_prompt("s1", "next", now=T + 20), [])
        self.assertEqual(self.db.execute("SELECT prompted FROM bindings").fetchone()[0], T + 20)

    def test_work_items_shown_by_wi_inbound_are_not_repeated(self):
        sources.on_prompt("s1", "wi:41000001", now=T)
        self.db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", ("wi:41000001", 5, T, "A", 0, 0, "c"))
        self.db.commit()
        self.assertEqual(sources.on_prompt("s1", "x", skip={"41000001"}, now=T + 1), [])
        self.assertEqual(self.db.execute("SELECT seen FROM bindings").fetchone()[0], 5)


@unittest.skipUnless(sources.BOARDS.exists() and sources.NODE.exists(), "needs the installed Hub boards CLI")
class BoardTest(unittest.TestCase):
    def test_cards_go_through_the_hub_cli(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as home, \
                patch.dict(os.environ, {"COPILOT_HOME": home, "SOURCE_WATCH_BOARD": "watch-test"}):
            card = {"id": "src-1", "issue": "Reply", "state": "action-needed", "recommendedActions": []}
            self.assertIsNone(sources.upsert(card)["prev"])
            self.assertEqual(sources.upsert({"id": "src-1", "status": "done"}, "resolve")["prev"], "action-needed")
            self.assertEqual(sources.upsert({"id": "src-1", "status": "again"}, "resolve")["prev"], "resolved")
            board = sources.board_call("board", {"boardId": "watch-test"})
            self.assertEqual([(i["state"], i["status"]) for i in board["items"]], [("resolved", "done")])
            with self.assertRaisesRegex(RuntimeError, "invalid"):
                sources.upsert({"id": "bad/id", "issue": "x"})


if __name__ == "__main__":
    unittest.main()
