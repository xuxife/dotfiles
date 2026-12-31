"""The read side: `inbound read` / `status` against `feed.py` over the same rows, importing the old feed,
the shadow comparison, the health card and who-am-I. Synthetic data only."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from support import KEY, T, StateCase, core, engine, legacy
from inbound import cli, compare, me, migrate, readapi
from inbound.core import Unknown

feed = legacy.borrow("feed")
intake = legacy.borrow("intake")
OLD = ("mail", "teams-mentions")
CHAT = "19:a1_b2@unq.gbl.spaces"
TEAM = "e121dbfd-0ec1-40ea-8af5-26075f6a731b"
SPACE = "19:813211c8a8f74e1c922c4fa932435933@thread.skype"


def mail(ref, at, sender, subject, conversation="C"):
    return ("mail", "", "", conversation * 32, ref * 32, T + at, sender, subject)


ROWS = [
    mail("A", -600, "becim@microsoft.com", "[PROD] Sev 3: ID 1234567: Something is slow"),
    mail("B", -500, "apprsvc@microsoft.com", "Approval Service Request Pending - A Thing", "D"),
    mail("C", -400, "ann.lee@microsoft.com", "Lunch on Friday?", "E"),
    mail("D", -300, "azuredevops@microsoft.com", "Build failed: pipeline 9 (main)", "F"),
    mail("E", -200, "noreply@microsoft.com", "Weekly digest", "G"),
    ("teams", TEAM, SPACE, "1797960206040", "1797960206099", T - 150, "", None),
    ("teams", "", CHAT, CHAT, "1797960206111", T - 100, "", None),
    mail("A", -600, "becim@microsoft.com", "[PROD] Sev 3: ID 1234567: Something is slow"),  # a duplicate is ignored
    mail("F", -900, "becim@microsoft.com", "[PROD] Sev 2: ID 7654321: Late indexed"),  # older time, newer cursor
]


def run(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


class FeedImport(StateCase):
    def setUp(self):
        super().setUp()
        self.path = Path(self.dir.name) / "old" / "events.sqlite3"
        self.old = intake.connect(self.path)
        self.addCleanup(self.old.close)
        with self.old:
            for source in OLD:
                self.old.execute("INSERT INTO progress VALUES (?, 0, ?, 'ok')", (source, T))
            intake.notify(self.old, T, ROWS)
        self.imported = migrate.from_feed(self.db, self.path)
        # The first tick after an import would set these; the contract below is read with the feeds healthy.
        self.db.execute("UPDATE subs SET ok=?, error=NULL", (T,))
        self.db.commit()
        self.new = readapi.reader()
        self.addCleanup(self.new.close)
        self.legacy = feed.reader(self.path)
        self.addCleanup(self.legacy.close)

    def test_the_import_counts_and_keeps_every_cursor(self):
        self.assertEqual(self.imported, {"events": 8, "subs": 2})
        old = [r[0] for r in self.old.execute("SELECT cursor FROM feed ORDER BY cursor")]
        new = [r[0] for r in self.db.execute("SELECT seq FROM events WHERE cls IS NOT NULL ORDER BY seq")]
        self.assertEqual(new, old)

    def test_import_is_idempotent_and_a_dry_run_changes_nothing(self):
        before = self.db.execute("SELECT count(*), max(seq) FROM events").fetchone()[:]
        self.assertEqual(migrate.from_feed(self.db, self.path), {"events": 0, "subs": 0})
        self.assertEqual(self.db.execute("SELECT count(*), max(seq) FROM events").fetchone()[:], before)
        self.db.execute("DELETE FROM events")
        self.db.execute("DELETE FROM subs")
        self.db.commit()
        self.assertEqual(migrate.from_feed(self.db, self.path, dry=True), {"events": 8, "subs": 2})
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 0)

    def test_read_is_the_feeds_read_for_every_way_of_asking(self):
        first = feed.read(self.legacy, T, after=0, limit=3)
        for ask in ({}, {"limit": 1}, {"kind": "icm", "after": 0}, {"kind": "mention", "after": 0}, {"after": 0, "limit": 3},
                    {"after": first["next_cursor"]}, {"start": T - 450}, {"after": 99}, {"kind": "human", "start": T - 1000}):
            with self.subTest(ask=ask):
                self.assertEqual(readapi.read(self.new, T, **ask), feed.read(self.legacy, T, **ask))
        self.assertEqual(readapi.text(readapi.read(self.new, T, limit=2)).splitlines()[-1], "next_cursor=9")

    def test_status_is_the_feeds_status(self):
        for now in (T, T + 1, T + feed.FRESH + 1):
            with self.subTest(now=now):
                old, new = feed.status(self.legacy, now), readapi.status(self.new, now)
                old["sources"].pop("teams-channel", None)
                self.assertEqual(new, old)

    def test_status_reports_a_stale_source_and_a_backoff_like_the_feed(self):
        self.db.execute("UPDATE subs SET strikes=2, next_due=?, error='throttled' WHERE key='mail'", (T + 600,))
        self.db.commit()
        with closing(readapi.reader()) as db:
            report = readapi.status(db, T + 10)
        self.assertEqual(report["backoff"], {"mail": {"strikes": 2, "until": core.utc(T + 600)}})
        self.assertEqual((report["stale"], report["sources"]["mail"]["health"], report["sources"]["mail"]["fresh"]),
                         (["mail"], "throttled", False))

    def test_cli_read_and_status_exit_codes(self):
        code, out = run("read", "--json", "--limit", "2")
        self.assertEqual((code, json.loads(out)["next_cursor"]), (0, 9))
        with patch("time.time", return_value=T + 1):
            self.assertEqual(run("status")[0], 0)
        with patch("time.time", return_value=T + 2000):
            code, out = run("status")
            self.assertEqual((code, json.loads(out)["stale"]), (1, ["mail", "teams-mentions"]))
            code, out = run("read", "--kind", "human")
            self.assertTrue(out.splitlines()[-1].endswith("STALE=mail,teams-mentions"))

    def test_cli_read_without_a_store_is_the_feeds_local_state_error(self):
        with patch.dict(os.environ, {"INBOUND_STATE": str(Path(self.dir.name) / "none")}):
            code, out = run("read")
        self.assertEqual((code, json.loads(out)["error"]), (1, "local-state"))

    def test_compare_feed_matches_then_names_the_difference(self):
        report = compare.compare(self.new, self.path, (T - 3600, T + 1), T)
        self.assertEqual((report["ok"], report["services"]["mail"]["matched"], report["services"]["teams"]["matched"]), (True, 6, 2))
        with self.old:
            intake.notify(self.old, T, [mail("G", -100, "ann.lee@microsoft.com", "Only the old one has this"),
                                        ("teams", "", CHAT, CHAT, "1797960206222", T - 50, "", None)])
        self.db.execute("DELETE FROM events WHERE id=?", ("E" * 32,))
        self.db.execute("UPDATE events SET cls='human' WHERE id=?", ("B" * 32,))
        self.db.commit()
        copy = Path(self.dir.name) / "old-copy.sqlite3"
        with closing(sqlite3.connect(copy)) as target:
            self.old.backup(target)
        with closing(readapi.reader()) as db:
            report = compare.compare(db, copy, (T - 3600, T + 1), T)
        mail_report, teams_report = report["services"]["mail"], report["services"]["teams"]
        self.assertEqual((report["ok"], mail_report["only_old"], mail_report["different"], mail_report["matched"]), (False, 2, 1, 4))
        self.assertEqual(teams_report["only_old"], 1)
        self.assertTrue(all(len(v) <= 60 for e in mail_report["examples"]["only_old"] for v in e.values() if isinstance(v, str) and v != e["id"]))
        self.assertNotIn("microsoft.com", json.dumps(report))
        code, out = run("compare-feed", "--feed", str(copy), "--window", f"{core.utc(T - 3600)}..{core.utc(T + 1)}")
        self.assertEqual((code, json.loads(out)["ok"]), (1, False))

    def test_the_window_stops_where_the_slower_side_had_read_to(self):
        self.db.execute("UPDATE subs SET cursor=? WHERE key='mail'", (json.dumps({"through": T - 350}),))
        self.db.commit()
        with closing(readapi.reader()) as db:
            report = compare.compare(db, self.path, (T - 3600, T + 1), T)
        self.assertEqual(report["services"]["mail"]["through"], core.utc(T - 350))
        self.assertEqual(report["services"]["mail"]["old"], report["services"]["mail"]["new"])


class Health(StateCase):
    def setUp(self):
        super().setUp()
        for name in OLD:
            self.db.execute("INSERT INTO subs(key, added, cursor, ok) VALUES (?, ?, ?, ?)", (name, T - 3600, json.dumps({"through": T - 60}), T - 60))
        self.db.commit()

    def health(self, now):
        return engine.health(self.db, now)

    def test_a_stale_feed_opens_one_card_and_recovery_resolves_it(self):
        self.assertEqual(self.health(T), "unchanged")
        self.assertEqual(self.upserts, [])
        self.assertEqual(self.health(T + 1000), "open")
        (mode, card), = self.upserts
        # The board rejects a source outside its fixed list (found by a live write, which a fake board cannot catch).
        self.assertEqual((mode, card["id"], card["state"], card["source"]), ("upsert", "inbound-health", "action-needed", "hub"))
        self.assertIn(card["priority"], ("urgent", "high", "normal", "low"))
        self.assertIn("mail", card["issue"])
        self.assertEqual(self.health(T + 1100), "unchanged")  # the same problem does not write again
        self.assertEqual(len(self.upserts), 1)
        self.db.execute("UPDATE subs SET cursor=?", (json.dumps({"through": T + 1190}),))
        self.assertEqual(self.health(T + 1200), "resolved")
        self.assertEqual([m for m, _ in self.upserts], ["upsert", "resolve"])
        self.assertEqual(self.health(T + 1300), "unchanged")

    def test_auth_is_a_high_priority_problem_for_a_feed_and_for_a_lane(self):
        self.db.execute("UPDATE subs SET error='auth' WHERE key='mail'")
        self.db.execute("INSERT INTO meta VALUES ('lane:teams', ?)", (json.dumps({"strikes": 1, "until": T + 300, "reason": "auth"}),))
        self.assertEqual(self.health(T), "open")
        (_, card), = self.upserts
        self.assertEqual(card["priority"], "high")
        self.assertIn("teams", card["issue"])
        self.assertIn("需要登录", card["issue"])

    def test_a_failed_board_write_is_retried_on_the_next_tick(self):
        def broken(card, mode="upsert"):
            raise OSError("board down")

        with patch.object(engine, "upsert", broken):
            self.assertEqual(self.health(T + 1000), "board-failed")
        self.assertEqual(self.health(T + 1001), "open")


class Me(StateCase):
    def setUp(self):
        super().setUp()
        self.skill = Path(self.dir.name) / "channels.json"
        self.skill.write_text(json.dumps({"me": {"displayNames": ["Reader One", "bad<name>"], "aliases": ["R@Example.com"]}}))
        self.enterContext(patch.object(me, "REGISTRY", self.skill))

    def test_names_come_from_me_json_else_from_the_skill_registry(self):
        self.assertEqual(me.load(), ({"reader one"}, {"r@example.com"}))
        me.path().write_text(json.dumps({"me": {"displayNames": ["Other Name"]}}))
        self.assertEqual(me.load(), ({"other name"}, set()))

    def test_init_seeds_me_json_once_and_never_overwrites(self):
        self.assertEqual(me.init(), (True, me.path()))
        self.assertEqual(oct(me.path().stat().st_mode & 0o777), "0o600")
        me.path().write_text(json.dumps({"me": {"displayNames": ["Kept Name"]}}))
        self.assertEqual(me.init(), (False, me.path()))
        self.assertEqual(me.load(), ({"kept name"}, set()))

    def test_no_file_naming_me_is_unknown(self):
        self.skill.unlink()
        with self.assertRaises(Unknown):
            me.load()
        code, out = run("me")
        self.assertEqual((code, json.loads(out)["error"]), (1, "me"))

    def test_the_cli_init_reports_what_it_wrote(self):
        code, out = run("me", "--init")
        self.assertEqual((code, json.loads(out)["written"], json.loads(out)["names"]), (0, True, 1))
        self.assertEqual(json.loads(run("me", "--init")[1])["written"], False)


if __name__ == "__main__":
    unittest.main()
