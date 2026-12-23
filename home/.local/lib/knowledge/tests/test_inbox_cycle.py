"""Offline source -> private review -> decision eligibility; no Host or sends."""
from contextlib import redirect_stdout
import fcntl
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_intake import CANARY, CHANNEL, CONFIG, NOW, TEAM, envelope, letter, message
from test_review import letter as detail, projection

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inbox_cycle as cycle
sys.path.pop(0)


class Cycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for module, folder in ((cycle.intake, "intake"), (cycle.review, "review"),
                               (cycle.decisions, "decisions")):
            self.enterContext(patch.object(module, "DB", self.home / folder / "store"))
        config = self.enterContext(patch.object(cycle.intake, "REGISTRY"))
        config.read_text.return_value = json.dumps(CONFIG)
        self.enterContext(patch.object(cycle.time, "time", return_value=NOW))
        self.addCleanup(os.umask, os.umask(0o077))
        self.calls = []
        self.mail = []
        self.replies = [message("2", -10, tagged=True)]
        self.replies[0]["body"]["content"] += " please confirm"
        self.fail_search = False

    def read(self, server, tool, args):
        self.calls.append(tool)
        if tool == "SearchMessagesQueryParameters":
            if "bodyPreview" in args["queryParameters"]:
                return envelope("value", self.mail)
            rows = [detail(m, "FYI") for m in self.mail
                    if "ge " + m["receivedDateTime"] in args["queryParameters"]]
            return projection(*rows)
        if tool == "SearchTeamMessagesQueryParameters":
            if self.fail_search:
                raise cycle.intake.Degraded("auth")
            container = {"moreResultsAvailable": False, "total": 0}
            return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}
        if tool == "ListChannelMessages":
            return envelope("messages", [message("1", -100)])
        if tool == "ListChannelMessageReplies":
            return envelope("replies", self.replies)
        self.fail(tool)

    def run_cli(self, *args, code=0):
        out = io.StringIO()
        with patch.object(cycle.intake, "amcp", self.read), patch.object(
                sys, "argv", ["inbox_cycle.py", *args]), redirect_stdout(out):
            self.assertEqual(cycle.main(), code, out.getvalue())
        self.assertNotIn(CANARY, out.getvalue())
        return json.loads(out.getvalue())

    def test_drain_bounded_and_resume_without_channel_or_duplicate_revisions(self):
        self.mail = [dict(letter(ch, -100+n), conversationId=ch*16, bodyPreview="Action needed")
                     for n, ch in enumerate("ABCDEFG")]
        first = self.run_cli(code=1)
        self.assertEqual((first["due"], first["current"]), (1, {"informational": 6, "awaiting_review": 1}))
        self.assertEqual(first["stale"], ["teams-channel"])
        self.assertNotIn("ListChannelMessages", self.calls)
        second = self.run_cli()
        self.assertEqual((second["due"], second["changes"]), (0, {"informational": 1}))
        self.assertEqual(second["decisions"], {"eligible": 0, "suppressed": 7})
        self.assertFalse(self.run_cli()["changes"])

    def test_channel_ask_held_during_outage_then_reply_supersedes(self):
        first = self.run_cli("--include-channel")
        self.assertEqual(first["decisions"]["eligible"], 1)
        self.assertFalse(self.run_cli("--include-channel")["changes"])
        self.fail_search = True
        outage = self.run_cli(code=1)
        self.assertEqual(outage["sources"]["teams-mentions"], "auth")
        self.assertEqual(outage["decisions"]["eligible"], 0)
        self.fail_search = False
        self.replies.append(message("3", -5, mine=True))
        resolved = self.run_cli("--include-channel")
        self.assertEqual(resolved["current"], {"self-replied": 1})
        self.assertEqual(resolved["decisions"]["eligible"], 0)
        for path in self.home.glob("*/store"):
            self.assertNotIn(CANARY.encode(), path.read_bytes())

    def test_conditional_channel_catches_uncovered_reply_without_repeating_the_lookback(self):
        self.replies = []
        flag = "--channel-if-needed"
        self.assertIn("teams-channel", self.run_cli(flag)["scanned"])
        self.calls.clear()
        with patch.object(cycle.time, "time", return_value=NOW+3601):
            stale = self.run_cli(flag)
        self.assertEqual(stale["stale"], ["teams-channel"])
        self.assertNotIn("ListChannelMessages", self.calls)
        self.replies = [message("2", 3602, tagged=True)]
        self.replies[0]["body"]["content"] += " please confirm"
        hit = ("teams", TEAM, CHANNEL, "1", "2", NOW+3602, True, False)
        with patch.object(cycle.intake, "mentions", return_value=[hit]), patch.object(
                cycle.time, "time", return_value=NOW+3610):
            tagged = self.run_cli(flag)
            repeated = self.run_cli(flag)
        self.assertEqual(tagged["decisions"]["eligible"], 1)
        self.assertIn("teams-channel", tagged["scanned"])
        self.assertNotIn("teams-channel", repeated["scanned"])
        self.assertEqual(self.calls.count("ListChannelMessages"), 1)
        self.assertFalse(repeated["changes"])

    def test_conditional_channel_retries_a_gap_and_refreshes_after_half_a_day(self):
        self.replies = []
        flag = "--channel-if-needed"
        self.run_cli(flag)
        for hour in range(1, 13):
            with patch.object(cycle.time, "time", return_value=NOW+hour*3600):
                report = self.run_cli(flag)
            self.assertEqual("teams-channel" in report["scanned"], hour == 12)
        with cycle.intake.connect(cycle.intake.DB) as inbox:
            inbox.execute("UPDATE progress SET health='interrupted' WHERE source='teams-channel'")
        inbox.close()
        with patch.object(cycle.time, "time", return_value=NOW+13*3600):
            resumed = self.run_cli(flag)
        self.assertIn("teams-channel", resumed["scanned"])
        self.assertEqual(resumed["sources"]["teams-channel"], "ok")

    def test_overlap_exits_without_touching_sources(self):
        folder = cycle.intake.DB.parent
        folder.mkdir(mode=0o700)
        lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        self.assertEqual(self.run_cli(code=75), {"error": "busy"})
        self.assertFalse(self.calls)
        self.assertFalse(cycle.intake.DB.exists())
