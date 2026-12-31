"""inbound engine: lanes, the due queue, backoff, discovery, ended subjects and adapter registration."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from support import T, WHO, StateCase, core, engine, fake
from inbound.core import Batch, Event, Unknown


class Lane(StateCase):
    """Fake adapters whose reads are recorded; subjects get explicit next_due values."""

    def setUp(self):
        super().setUp()
        self.upsert = self.enterContext(patch.object(engine, "upsert", return_value={"prev": None}))
        self.bark = self.enterContext(patch.object(engine, "bark", return_value="dry"))
        self.lock, self.running, self.peak, self.order = threading.Lock(), 0, 0, []

    def reader(self, delay=0.0, fail=None):
        def read(ref, ctx):
            with self.lock:
                self.running += 1
                self.peak = max(self.peak, self.running)
                self.order.append(ref["key"])
            try:
                time.sleep(delay)
                if fail:
                    raise fail
                return Batch([], cursor=1)
            finally:
                with self.lock:
                    self.running -= 1
        return read

    def adapters(self, **modules):
        return self.enterContext(patch.dict(core.ADAPTERS, modules, clear=True))

    def subject(self, adapter, name, due=0):
        engine.add(self.db, adapter, {"key": name}, now=T)
        self.db.execute("UPDATE subjects SET next_due=? WHERE key=?", (due, name))
        self.db.commit()

    def due(self, name):
        return self.row(name)["next_due"]


class LaneTest(Lane):
    def test_lanes_run_in_parallel_and_calls_inside_a_lane_are_serial(self):
        started, finished, counted = threading.Event(), threading.Event(), self.reader(0.05)

        def slow(ref, ctx):
            started.set()
            if not finished.wait(5):
                raise Unknown("serial")  # the other lane never ran while this one was running
            return counted(ref, ctx)

        def quick(ref, ctx):
            if not started.wait(5):
                raise Unknown("serial")
            finished.set()
            return Batch([], cursor=1)
        self.adapters(a=fake("a", slow, lane="alpha"), b=fake("b", quick, lane="beta"))
        for name in ("a:1", "a:2", "a:3"):
            self.subject("a", name)
        self.subject("b", "b:1")
        report = engine.tick(now=T, who=WHO)
        self.assertEqual(sorted(report["checked"]), ["a:1", "a:2", "a:3", "b:1"])
        self.assertTrue(all(v == "ok:0 new" for v in report["checked"].values()), report)
        self.assertEqual(self.peak, 1)

    def test_throttle_blocks_only_its_own_lane_and_backs_off_5_to_60_minutes(self):
        self.adapters(t=fake("t", self.reader(fail=Unknown("throttled")), lane="teams"),
                      w=fake("w", self.reader(), lane="ado"))
        self.subject("t", "t:1")
        self.subject("t", "t:2", due=1)
        self.subject("w", "w:1")
        report = engine.tick(now=T, who=WHO)
        self.assertEqual((report["checked"]["t:1"], report["checked"]["w:1"], report["deferred"]),
                         ("unknown:throttled", "ok:0 new", 1))
        self.assertEqual(json.loads(self.db.execute("SELECT value FROM meta WHERE name='lane:teams'").fetchone()[0])
                         ["until"], T + 300)
        self.db.execute("UPDATE subjects SET next_due=0 WHERE key='t:1'")
        self.db.commit()
        self.assertEqual(engine.tick(now=T + 100, who=WHO)["checked"], {})
        for now, until in ((T + 301, T + 301 + 600), (T + 1000, T + 1000 + 1200), (T + 3000, T + 3000 + 2400),
                           (T + 6000, T + 6000 + 3600), (T + 10000, T + 10000 + 3600)):
            self.db.execute("UPDATE subjects SET next_due=0")
            self.db.commit()
            engine.tick(now=now, who=WHO)
            self.assertEqual(json.loads(self.db.execute("SELECT value FROM meta WHERE name='lane:teams'")
                                        .fetchone()[0])["until"], until)

    def test_a_good_read_clears_the_lane_backoff(self):
        state = {"fail": True}

        def read(ref, ctx):
            if state["fail"]:
                raise Unknown("auth")
            return Batch([], cursor=1)
        self.adapters(t=fake("t", read))
        self.subject("t", "t:1")
        engine.tick(now=T, who=WHO)
        state["fail"] = False
        engine.tick(now=T + 400, who=WHO)
        self.assertIsNone(self.db.execute("SELECT 1 FROM meta WHERE name='lane:teams'").fetchone())
        self.assertEqual(self.row("t:1")["error"], None)


class DueQueueTest(Lane):
    def test_oldest_next_due_goes_first(self):
        self.adapters(a=fake("a", self.reader(), lane="alpha"))
        for name, due in (("a:late", 30), ("a:early", 10), ("a:mid", 20)):
            self.subject("a", name, due)
        engine.tick(now=T, who=WHO)
        self.assertEqual(self.order, ["a:early", "a:mid", "a:late"])

    def test_budget_exhaustion_keeps_next_due_and_goes_first_next_tick(self):
        self.adapters(a=fake("a", self.reader(0.2), lane="alpha"))
        for name, due in (("a:1", 30), ("a:2", 20), ("a:3", 10)):
            self.subject("a", name, due)
        report = engine.tick(budget=0.1, now=T, who=WHO)
        self.assertEqual((list(report["checked"]), report["deferred"]), (["a:3"], 2))
        self.assertEqual((self.due("a:2"), self.due("a:1")), (20, 30))
        self.assertEqual(self.due("a:3"), T + 300)
        self.order.clear()
        engine.tick(now=T + 10, who=WHO)
        self.assertEqual(self.order, ["a:2", "a:1"])

    def test_unknown_backs_off_per_subject_then_recovers(self):
        for error, reason in ((ValueError("x"), "malformed"), (Unknown("odd"), "odd")):
            with self.subTest(reason=reason):
                self.adapters(a=fake("a", self.reader(fail=error), lane="alpha"))
                self.subject("a", f"a:{reason}")
                engine.tick(now=T, who=WHO)
                engine.tick(now=T + 300, who=WHO)
                row = self.row(f"a:{reason}")
                self.assertEqual((row["error"], row["strikes"], row["next_due"]), (reason, 2, T + 300 + 600))
        self.adapters(a=fake("a", self.reader(), lane="alpha"))
        engine.tick(now=T + 5000, who=WHO)
        row = self.row("a:odd")
        self.assertEqual((row["error"], row["strikes"], row["next_due"]), (None, 0, T + 5300))

    def test_off_switch_skips_the_pass(self):
        with patch.dict("os.environ", {"INBOUND": "off"}):
            self.assertEqual(engine.tick(now=T, who=WHO), {"skipped": "off"})


class RulesTest(Lane):
    def setUp(self):
        super().setUp()
        self.events = []
        self.adapters(a=fake("a", lambda ref, ctx: Batch(list(self.events), cursor=len(self.events)), lane="alpha"))
        engine.add(self.db, "a", {"key": "a:1", "url": "https://example.test/1"}, "s1", since=T, now=T)

    def event(self, id, actor, at, **kw):
        self.events.append(Event(id=id, subject="a:1", at=at, actor=actor, mine=actor == "Reader", text=f"t{id}", **kw))

    def test_noise_is_logged_and_never_carded(self):
        self.event(1, "Bot", T + 10, attention="noise")
        engine.tick(now=T + 300, who=WHO)
        self.assertEqual(self.db.execute("SELECT attention FROM events").fetchall()[0][0], "noise")
        self.upsert.assert_not_called()
        self.assertIsNone(self.row("a:1")["activity"])

    def test_direct_event_makes_a_high_card_and_bark(self):
        self.event(1, "Bob", T + 10, kind="request", attention="direct")
        engine.tick(now=T + 300, who=WHO)
        item = self.upsert.call_args.args[0]
        self.assertEqual((item["priority"], item["state"], item["id"]), ("high", "action-needed", engine.card_id("a:1")))
        self.assertEqual(self.bark.call_count, 1)

    def test_ended_subject_is_resolved_and_leaves_the_queue(self):
        self.adapters(a=fake("a", lambda ref, ctx: Batch([], ended=True), lane="alpha"))
        engine.tick(now=T + 300, who=WHO)
        self.assertEqual(self.upsert.call_args.args[1], "resolve")
        self.assertEqual(engine.tick(now=T + 100000, who=WHO)["checked"], {})

    def test_events_already_logged_are_not_news_twice(self):
        self.event(1, "Bob", T + 10)
        engine.tick(now=T + 300, who=WHO)
        engine.tick(now=T + 700, who=WHO)
        self.assertEqual((self.upsert.call_count, self.db.execute("SELECT count(*) FROM events").fetchone()[0]), (1, 1))

    def test_events_older_than_14_days_are_pruned_but_a_prompted_subject_stays(self):
        self.event(1, "Bob", T + 10)
        engine.tick(now=T + 300, who=WHO)
        self.db.execute("UPDATE bindings SET prompted=?", (T + 14 * 86400,))
        self.assertEqual(engine.prune(self.db, T + 15 * 86400), [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 0)


class DiscoverTest(Lane):
    def test_a_feed_baselines_first_then_cards_news_and_adopts_new_subjects(self):
        rows = []

        def discover(ctx, cursor):
            return Batch([e for e in rows], cursor=len(rows))
        self.adapters(inbox=fake("inbox", None, lane="alpha", discover=discover, CARDS=True))
        with patch.object(core, "FEEDS", ["inbox"]):
            rows.append(Event("1", "inbox:x", T - 50, "Bob", False, text="old"))
            engine.tick(now=T, who=WHO)
            self.upsert.assert_not_called()
            self.assertEqual(self.row("inbox:x")["owner"], "auto")
            rows.append(Event("2", "inbox:x", T + 100, "Bob", False, text="new"))
            rows.append(Event("3", "inbox:y", T + 120, "Ann", False, kind="request", attention="direct", text="ask"))
            engine.tick(now=T + 300, who=WHO)
            self.assertEqual(sorted(i.args[0]["id"] for i in self.upsert.call_args_list),
                             sorted(engine.card_id(k) for k in ("inbox:x", "inbox:y")))
            self.assertEqual(self.bark.call_count, 1)
            self.assertEqual(self.db.execute("SELECT cursor FROM subs WHERE key='inbox'").fetchone()[0], "3")
            self.assertEqual(engine.tick(now=T + 400, who=WHO)["checked"], {})


class RegistrationTest(Lane):
    def test_a_new_adapter_is_one_file_and_a_line_in_sources_json(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(core.ADAPTERS, clear=True), \
                patch.object(core, "FEEDS", []):
            adapters = Path(folder) / "adapters"
            adapters.mkdir()
            (adapters / "ping.py").write_text(
                "from inbound.core import Batch, Event\n"
                "NAME, LANE, CADENCE = 'ping', 'local', 60\n"
                "def claim(text):\n"
                "    return [{'key': 'ping:' + t[5:], 'url': ''} for t in text.split() if t.startswith('ping:')]\n"
                f"def read(ref, ctx):\n    return Batch([Event('1', ref['key'], {T + 5}, 'Ann', False, text='pong')])\n")
            (Path(folder) / "sources.json").write_text(json.dumps({"adapters": ["ping"], "feeds": []}))
            self.addCleanup(sys.modules.pop, "inbound.adapters.ping", None)
            core.load(Path(folder) / "sources.json", adapters)
            self.assertEqual(list(core.ADAPTERS), ["ping"])
            (name, ref), = core.claims("see ping:7 now")
            engine.add(self.db, name, ref, "s1", now=T)
            self.assertEqual(engine.tick(now=T + 10, who=WHO)["checked"], {"ping:7": "ok:1 new card=new"})

    def test_an_adapter_without_a_lane_is_refused(self):
        with patch.dict(core.ADAPTERS, clear=True), self.assertRaises(ValueError):
            core.register(type("M", (), {"NAME": "x", "CADENCE": 1}))

    def test_event_rejects_unknown_kind_and_caps_text(self):
        with self.assertRaises(ValueError):
            Event("1", "k", 0, "a", False, kind="chat")
        self.assertEqual(len(Event("1", "k", 0, "a", False, text="x" * 500).text), 300)


if __name__ == "__main__":
    unittest.main()
