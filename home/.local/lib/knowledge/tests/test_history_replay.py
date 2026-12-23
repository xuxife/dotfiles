"""Synthetic, in-memory fixtures only. No access to the developer's history."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import history_replay as replay


DAY = replay.midnight("2026-01-01")


def event(kind, second=0, **data):
    item = dict(timestamp=(DAY + timedelta(seconds=second)).isoformat(), type=kind, data=data)
    return json.dumps(item).encode() + b"\n"


def episode(text, prefix, offset=0, success=True):
    return [
        event("user.message", offset, content=text),
        event("tool.execution_start", offset + 1, toolName="A", toolCallId=prefix + "a"),
        event("tool.execution_complete", offset + 2, success=False, toolCallId=prefix + "a",
              error={"code": "E"}),
        event("tool.execution_start", offset + 3, toolName="B", toolCallId=prefix + "b"),
        event("tool.execution_complete", offset + 4, success=success, toolCallId=prefix + "b"),
    ]


class MemoryLog:
    def __init__(self, sid, offset, *lines):
        self.raw = event("session.start", offset, sessionId=sid) + b"".join(lines)

    def open(self, mode):
        return BytesIO(self.raw)


class ReplayTests(unittest.TestCase):
    def test_review_pointers_find_late_feedback_without_exporting_text(self):
        with tempfile.TemporaryDirectory() as home:
            sid = str(uuid.uuid4())
            path = Path(home) / ".copilot/session-state" / sid / "events.jsonl"
            path.parent.mkdir(parents=True)
            when = datetime.now(timezone.utc) - timedelta(minutes=1)
            feedback = "还有问题吗？\n以后用table汇报 PRIVATE_TEXT"

            def record(kind="user.message", **data):
                return {"timestamp": when.isoformat(), "id": str(uuid.uuid4()), "type": kind, "data": data}

            actual = dict(record(content=feedback), id=str(uuid.UUID(int=2)))
            duplicate = dict(record(content=feedback), id=str(uuid.UUID(int=1)))
            entries = [record("session.start", sessionId=sid), record(content="other topic"),
                       record("session.resume"), record(content="other", transformedContent=feedback),
                       record(content=feedback, source="external"),
                       record(content=feedback, attachments=[{"type": "file"}]),
                       dict(record(content=feedback), parentAgentId="child"),
                       dict(record(content=feedback), isInjected=True),
                       record(content="“" + feedback + "”"), record(content=feedback + "?"),
                       actual, duplicate, record(content="Always run tests", automationId="auto")]
            path.write_text("".join(json.dumps(e) + "\n" for e in entries))

            def run():
                return subprocess.run([sys.executable, "-B", str(Path(replay.__file__).with_name("router.py")),
                                       "find", "--corrections"], text=True, capture_output=True,
                                      env=dict(os.environ, HOME=home))

            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["candidates"], [{"at": when.isoformat(), "session": sid,
                                                     "event": actual["id"], "topics": ["reporting"]}])
            self.assertEqual(report["duplicates"], 1)
            self.assertNotIn("PRIVATE_TEXT", result.stdout + result.stderr)
            path.write_text(path.read_text().replace('"session.resume"', 'BAD'))
            partial = run()
            self.assertNotEqual(partial.returncode, 0)
            self.assertEqual(json.loads(partial.stdout)["gaps"], {"malformed": 1})

    def extract(self, lines):
        return list(replay.extract(BytesIO(b"".join(lines)), "s", DAY, DAY + timedelta(days=1),
                                   set(), Counter()))

    def test_index_keeps_archived_ids_and_missing_outcomes_explicit(self):
        db = sqlite3.connect(":memory:")
        db.executescript("""
            create table sessions(id text, is_archived integer);
            insert into sessions values ('current',0), ('past',1);
            create table turns(session_id text);
            insert into turns values ('past'), ('orphan');
        """)
        counts = Counter()
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "is_symlink", return_value=False), \
                patch.object(sqlite3, "connect", return_value=db) as connect:
            ids, turns = replay.index(Path.cwd(), counts)
        self.assertIn("?mode=ro", connect.call_args.args[0])
        self.assertEqual(ids, {"current", "past", "orphan"})
        self.assertEqual(counts["index_archive_markers"], 1)
        self.assertEqual(counts["orphan_turn_sessions"], 1)
        self.assertNotIn("current", turns)

    def test_frozen_split_and_copied_episodes(self):
        day = 86400
        logs = {
            "s": MemoryLog("s", 0, *episode("synthetic north 12", "n"),
                           *episode("second interaction", "new", 10),
                           *episode("after the boundary", "late", day)),
            "t": MemoryLog("t", 20, *episode("synthetic south", "s", 20)),
            "u": MemoryLog("u", day, *episode("synthetic north 99", "copy", day)),
            "v": MemoryLog("v", day, *episode("synthetic west", "w", day)),
            "z": MemoryLog("z", 2 * day, *episode("synthetic east", "e", 2 * day)),
        }
        with patch.object(replay, "inventory", return_value=logs):
            result = replay.replay(None, DAY + timedelta(days=1), DAY + timedelta(days=2))
        self.assertEqual(result["discovery"]["paired"], 2)
        self.assertEqual(result["holdout"]["duplicate_sessions"], 1)
        self.assertEqual(result["inventory"]["outside_window"], 1)
        self.assertEqual(result["comparison"]["trials"], 1)
        self.assertEqual(result["comparison"]["wins"], 1)
        self.assertNotIn("synthetic", json.dumps(result))

    def test_missing_compacted_parallel_and_automated_events_do_not_bridge(self):
        lines = episode("synthetic workflow", "x")
        self.assertEqual(len(self.extract(lines[:3] + [event("session.info", 2)] + lines[3:])), 1)
        for barrier in (event("session.compaction_complete"), b"malformed\n",
                        event("session.resume", 2),
                        event("user.message", source="system"),
                        event("tool.execution_start", 3, toolName="Z", toolCallId="z"),
                        event("tool.execution_complete", 3, toolCallId="unknown", success=True)):
            self.assertFalse(self.extract(lines[:3] + [barrier] + lines[3:]))
        self.assertFalse(self.extract([event("user.message", source="automation")] + lines))
        self.assertFalse(self.extract([event("user.message", content="scheduled automation")] + lines))
        with patch.object(replay, "MAX_LINE", 256):
            self.assertFalse(self.extract(lines[:3] + [b"?" * 512 + b"\n"] + lines[3:]))
        self.assertFalse(self.extract(lines[:3] + episode("unused", "x", 600)[3:]))

    def test_immediate_failure_is_not_relabelled_by_later_success(self):
        failed = episode("untrusted synthetic data", "x", success=False)
        rows = self.extract(failed + episode("unused", "later", 10)[3:])
        self.assertEqual(len(rows), 1)
        metrics, _ = replay.score(rows, {})
        self.assertEqual(metrics["failed_switch"], 1)
        self.assertEqual(metrics["baseline_hits"] + metrics["shadow_hits"], 0)

    def test_synthetic_correction_reuse_abstention_and_supersession(self):
        # Simulate independently verified replacements; real logs only carry proxies.
        def trial(i, tool, success=True):
            return replay.Trial(bytes([i]), DAY + timedelta(seconds=i), (b"A", b"E"),
                                tool, success, str(i))

        first = trial(1, b"B")
        self.assertFalse(replay.learn([first, first])[0])
        discovery = [first, trial(2, b"B")]
        frozen, _ = replay.learn(discovery)
        later = [trial(3, b"B"), trial(4, b"A"), trial(5, b"C"), trial(6, b"C")]
        metrics, refs = replay.score(later, frozen)
        self.assertEqual((metrics["wins"], metrics["losses"], metrics["changed_both_miss"]),
                         (1, 1, 2))
        self.assertEqual(refs["wins"]["discovery"], ("1", "2"))
        self.assertEqual(frozen[first.key].tool, b"B")
        self.assertFalse(replay.learn(discovery + [trial(3, b"B", False)])[0])
        self.assertFalse(replay.learn(discovery + later[:-1])[0])
        # Separate later retrain, never used to score the holdout above.
        revised, stats = replay.learn(discovery + later)
        self.assertEqual(stats["supersessions"], 1)
        self.assertEqual(revised[first.key].tool, b"C")


if __name__ == "__main__":
    unittest.main()
