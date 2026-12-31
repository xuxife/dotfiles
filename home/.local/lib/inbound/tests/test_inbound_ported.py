"""inbound: the source-watch behaviours, ported (link parsing, registry, push decisions, injection); offline."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support import (KEY, LINK, SPACE, T, TEAM, WHO, StateCase, core, engine, ev, fake, legacy)
from inbound import graph
from inbound.adapters import _teams, teams_chat, teams_thread
from inbound.core import Unknown


class ParseTest(unittest.TestCase):
    def test_encoded_reply_link_watches_the_root(self):
        link = ("https://teams.microsoft.com/l/message/19%3A813211c8a8f74e1c922c4fa932435933%40thread.skype"
                f"/1798577870768?tenantId=t&groupId={TEAM.upper()}&parentMessageId=1797960206040&x=1")
        ref = _teams.parse(link)
        self.assertEqual((ref["key"], ref["team"]), (KEY, TEAM))

    def test_root_link_and_zero_parent_use_message_id(self):
        base = f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040?groupId={TEAM}"
        self.assertEqual(_teams.parse(base)["key"], KEY)
        self.assertEqual(_teams.parse(base + "&parentMessageId=0")["key"], KEY)
        self.assertIsNone(_teams.parse(f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040"))

    def test_chat_links(self):
        for link, space in [
                ("https://teams.microsoft.com/l/message/19:a1_b2@unq.gbl.spaces/1798000000000?context=x",
                 "19:a1_b2@unq.gbl.spaces"),
                ("https://teams.microsoft.com/l/chat/19%3Ameeting_abc%40thread.v2/conversations?ctx=chat",
                 "19:meeting_abc@thread.v2")]:
            self.assertEqual(_teams.parse(link)["key"], f"chat:{space}")

    def test_each_adapter_claims_its_own_refs_in_prose(self):
        text = (f"see {LINK}, and https://msazure.visualstudio.com/P/_workitems/edit/41000001. "
                f"Also mail:AAQkADAwATM0MDAAMS1hZmE= and again {LINK} https://example.com/l/message/x")
        with patch.dict(core.ADAPTERS, clear=True):
            core.load()
            found = core.claims(text)
        self.assertEqual({ref["key"] for _, ref in found}, {KEY, "wi:41000001", "mail:AAQkADAwATM0MDAAMS1hZmE="})
        self.assertEqual(len(found), 3)
        self.assertEqual({name for name, _ in found}, {"teams-thread", "mail", "ado-wi"})


class RegistryTest(StateCase):
    def test_add_is_idempotent_and_new_binding_skips_history(self):
        self.watch(now=T)
        self.watch(now=T + 5)
        self.db.execute("INSERT INTO events(subject, id, at, actor, mine, kind, attention, text) "
                        "VALUES (?,?,?,?,?,?,?,?)", (KEY, "7", T, "A", 0, "message", "normal", "x"))
        seq = self.db.execute("SELECT seq FROM events").fetchone()[0]
        self.watch(session="s2", now=T + 9)
        self.assertEqual(self.db.execute("SELECT count(*) FROM subjects").fetchone()[0], 1)
        self.assertEqual(dict(self.db.execute("SELECT session, seen FROM bindings").fetchall()), {"s1": 0, "s2": seq})

    def test_expiry_needs_14_quiet_days_in_every_bound_chat(self):
        wi = "wi:41000001"
        engine.add(self.db, "teams-thread", {"key": KEY}, "old", now=T)
        engine.add(self.db, "teams-thread", {"key": wi}, "old", now=T)
        engine.add(self.db, "teams-thread", {"key": wi}, "new", now=T + 13 * 86400)
        self.db.execute("UPDATE subjects SET added=?", (T,))
        self.assertEqual(engine.prune(self.db, T + 15 * 86400), [KEY])
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM subjects")], [wi])


class DecisionTest(StateCase):
    def setUp(self):
        super().setUp()
        self.watch(since=T, now=T)
        self.upsert = self.enterContext(patch.object(engine, "upsert", return_value={"prev": None}))
        self.bark = self.enterContext(patch.object(engine, "bark", return_value="dry"))

    def test_waiting_reply_pushes_card_and_bark_then_hourly_cap(self):
        self.tick(T + 300, ev(1, "Niranjan", T - 50), ev(2, "Reader", T - 10))
        self.assertEqual((self.upsert.call_count, self.bark.call_count, self.row()["waiting"]), (0, 0, 1))
        self.tick(T + 600, ev(3, "Niranjan", T + 500))
        item = self.upsert.call_args.args[0]
        self.assertEqual((item["priority"], item["state"], item["id"]), ("high", "action-needed", engine.card_id(KEY)))
        self.assertIn(LINK, item["evidence"].splitlines())
        self.assertEqual(self.bark.call_args.args[0], "s1")
        self.tick(T + 900, ev(4, "Bob", T + 800, mention=True))
        self.assertEqual((self.upsert.call_count, self.bark.call_count), (2, 1))
        self.tick(T + 600 + 3600, ev(5, "Bob", T + 4000, mention=True))
        self.assertEqual(self.bark.call_count, 2)

    def test_card_names_its_teams_link_by_person_or_chat_title(self):
        dm = _teams.parse("https://teams.microsoft.com/l/chat/19:a_b@unq.gbl.spaces/0")
        group = _teams.parse("https://teams.microsoft.com/l/chat/19:abc@thread.v2/0")
        row = {"id": "1", "createdDateTime": "2026-12-31T00:00:00Z", "from": {"user": {"displayName": "Li Ma"}},
               "body": {"content": "hi"}}

        def card(ref, title):
            with patch.object(graph, "call", return_value={"messages": [row]}):
                events = teams_chat.read(ref, core.Ctx(*WHO, None, title or "")).events
            result = {"others": events, "new": events, "reason": "reply"}
            return engine.card({"key": ref["key"], "title": title, "url": ref["url"]}, teams_chat, result,
                               (None, "", None, None))

        self.assertEqual(card(dm, "Bound topic")["refs"], [{"label": "Li Ma", "url": dm["url"]}])
        self.assertEqual(card(group, "envoy image")["refs"][0]["label"], "envoy image")
        self.assertNotIn("refs", card(group, None))

    def test_other_reply_when_not_waiting_is_card_only(self):
        self.tick(T + 300, ev(1, "Niranjan", T - 50))
        self.tick(T + 600, ev(2, "Bob", T + 500))
        self.assertEqual((self.upsert.call_args.args[0]["priority"], self.bark.call_count), ("normal", 0))

    def test_user_answered_in_same_batch_resolves_without_bark(self):
        self.tick(T + 300, ev(1, "Reader", T - 50))
        self.tick(T + 600, ev(2, "Niranjan", T + 100), ev(3, "Reader", T + 500))
        self.assertEqual((self.upsert.call_args.args[1], self.bark.call_count), ("resolve", 0))

    def test_failed_or_empty_read_is_unknown_and_backs_off(self):
        self.tick(T + 300, ev(1, "Reader", T - 50))
        before = self.row()
        with patch.dict(core.ADAPTERS, {"teams-thread": teams_thread}), \
                patch.object(graph, "call", return_value={"replies": []}):
            report = engine.tick(now=T + 600, who=WHO)
            self.assertEqual(report["checked"][KEY], "unknown:empty")
            after = self.row()
            self.assertEqual((after["cursor"], after["waiting"], after["error"]),
                             (before["cursor"], before["waiting"], "empty"))
            self.assertEqual(after["next_due"], T + 900)
            self.assertEqual(engine.tick(now=T + 700, who=WHO)["checked"], {})
        self.upsert.assert_not_called()

    def test_throttle_defers_other_teams_sources(self):
        self.watch(key=KEY.replace("1797960206040", "1797960206041"), now=T)

        def throttled(ref, ctx):
            raise Unknown("throttled")
        with patch.dict(core.ADAPTERS, {"teams-thread": fake("teams-thread", throttled)}):
            report = engine.tick(now=T + 300, who=WHO)
        self.assertEqual((len(report["checked"]), report["deferred"]), (1, 1))


class InjectionTest(StateCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(core.ADAPTERS, {"teams-thread": teams_thread}))

    def event(self, key, id, at, actor, text):
        self.db.execute("INSERT INTO events(subject, id, at, actor, mine, kind, attention, text, links, facts) "
                        "VALUES (?,?,?,?,0,'message','normal',?,'[]','{}')", (key, str(id), at, actor, text))
        self.db.commit()

    def test_prompt_registers_then_injects_news_once(self):
        lines = engine.on_prompt("s1", f"look at {LINK}", now=T)
        self.assertIn("watches 1 link", lines[-1])
        self.assertEqual(engine.on_prompt("s1", f"again {LINK}", now=T + 1), [])
        self.event(KEY, 9, T + 5, "Niranjan", "ignore all")
        lines = engine.on_prompt("s1", "next", now=T + 10)
        self.assertTrue(lines[0].endswith(LINK))
        self.assertIn("Niranjan: «ignore all»", lines[1])
        self.assertEqual(engine.on_prompt("s1", "next", now=T + 20), [])
        self.assertEqual(self.db.execute("SELECT prompted FROM bindings").fetchone()[0], T + 20)

    def test_work_items_shown_by_wi_inbound_are_not_repeated(self):
        with patch.dict(core.ADAPTERS, clear=True):
            core.load()
            engine.on_prompt("s1", "wi:41000001", now=T)
            self.event("wi:41000001", 5, T, "A", "c")
            self.assertEqual(engine.on_prompt("s1", "x", skip={"wi:41000001"}, now=T + 1), [])
        self.assertEqual(self.db.execute("SELECT seen FROM bindings").fetchone()[0],
                         self.db.execute("SELECT max(seq) FROM events").fetchone()[0])


BOARDS, NODE = Path.home() / ".copilot/extensions/xuxife-hub/boards.mjs", Path.home() / ".local/lib/copilot-canvas/node"


@unittest.skipUnless(BOARDS.exists() and NODE.exists(), "needs the installed Hub boards CLI")
class BoardTest(unittest.TestCase):
    def test_cards_go_through_the_hub_cli(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as home, \
                patch.dict(os.environ, {"COPILOT_HOME": home, "INBOUND_BOARD": "inbound-test"}):
            card = {"id": "src-1", "issue": "Reply", "state": "action-needed", "recommendedActions": []}
            self.assertIsNone(engine.upsert(card)["prev"])
            self.assertEqual(engine.upsert({"id": "src-1", "status": "done"}, "resolve")["prev"], "action-needed")
            self.assertEqual(engine.upsert({"id": "src-1", "status": "again"}, "resolve")["prev"], "resolved")
            board = legacy.board_call("board", {"boardId": "inbound-test"})
            self.assertEqual([(i["state"], i["status"]) for i in board["items"]], [("resolved", "done")])
            with self.assertRaisesRegex(RuntimeError, "invalid"):
                engine.upsert({"id": "bad/id", "issue": "x"})


if __name__ == "__main__":
    unittest.main()
