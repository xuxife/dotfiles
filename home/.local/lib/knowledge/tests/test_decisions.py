"""Offline CLI replay with synthetic intake, review, Host log and HOME."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
import uuid

from test_review import OWN, letter, projection

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))
import review as r
sys.path.pop(0)

CHANNEL = "19:synthetic@thread.tacv2"
CHAT = "19:synthetic@thread.v2"
TEAM = str(uuid.uuid4())
PRIVATE = "NEVER_COPY_TEXT"


def uid():
    return str(uuid.uuid4())


def event(kind, **data):
    return {"id": uid(), "type": kind, "data": data,
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat()}


class Decisions(unittest.TestCase):
    def setUp(self):
        self.home = Path.cwd() / ("decisions-" + uid())
        self.home.mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree, self.home)
        self.session = uid()
        self.log = self.home / ".copilot/session-state" / self.session / "events.jsonl"
        self.log.parent.mkdir(parents=True)
        self.header = event("session.start", sessionId=self.session)
        self.write([])
        state = self.home / ".local/state"
        self.file = state / "runtime-decisions/decisions.sqlite3"
        self.intake = state / "runtime-intake/events.sqlite3"
        self.review = state / "runtime-review/review.sqlite3"
        self.queue = r.i.connect(self.intake)
        self.addCleanup(self.queue.close)
        self.jobs = r.i.private_db(self.review)
        self.addCleanup(self.jobs.close)
        self.now = int(time.time())
        with self.queue:
            self.queue.executemany("INSERT INTO progress VALUES (?,0,?,'ok')",
                                   [(s, self.now) for s in r.i.SOURCES])
        self.add(1, 2)
        self.refresh()
        self.key = self.jobs.execute("SELECT work,revision FROM jobs").fetchone()
        self.forms = {}

    def add(self, root, ref, mentioned=True, mine=False):
        with self.queue:
            self.queue.execute("INSERT INTO events VALUES ('teams',?,?,?,?,?,?,?)",
                               (TEAM, CHANNEL, str(root), str(ref), self.now - 200 + ref,
                                mentioned, mine))

    def refresh(self):
        def read(server, tool, args):
            if tool == "GetMyDetails":
                return {"mail": OWN, "proxyAddresses": ["SMTP:" + OWN]}
            if tool == "SearchMessagesQueryParameters":
                return projection(letter({"id": "2" * 16, "conversationId": "1" * 16,
                                          "receivedDateTime": r.i.utc(self.now-10)}, "please review"))
            rows = [{"id": ref, "createdDateTime": r.i.utc(at),
                     "from": {"displayName": "test" if mine else "other"},
                     "body": {"content": "<at>test</at> could you check?" if tag else "ok"}}
                    for ref, at, tag, mine in self.queue.execute(
                        "SELECT ref,occurred,mentioned,mine FROM events WHERE root=?",
                        (args.get("chatId", args["messageId"]),))]
            if tool == "GetChatMessage":
                return rows[0]
            return {"hasMoreResults": False, "replies": rows}

        r.run(self.queue, self.jobs, self.now, {"test"}, read)

    def cli(self, *args, session=None, ok=True):
        result = subprocess.run([sys.executable, "-I", "-B", str(LIB / "decisions.py"), *args],
                                env={"HOME": str(self.home),
                                     "COPILOT_AGENT_SESSION_ID": session or self.session},
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(PRIVATE, result.stdout)
        self.assertNotIn(CHANNEL, result.stdout)
        if ok is not None:
            self.assertEqual(result.returncode, 0 if ok else 1, result.stdout)
        response = json.loads(result.stdout)
        if args and args[0] == "reserve" and result.returncode == 0:
            self.forms[response["decision"]] = response["requestedSchema"]
        return response

    def write(self, events):
        self.log.write_text("".join(json.dumps(e) + "\n" for e in [self.header, *events]))

    def trace(self, decision, choice="A", **extra):
        key = "decision_" + decision
        schema = deepcopy(self.forms.get(decision, {"properties": {key: {"type": "string"}}}))
        args = {"message": PRIVATE, "requestedSchema": schema}
        reply = {"responseKind": "ask_user", "message": PRIVATE,
                 "requestedSchema": {"type": "object", **deepcopy(schema)},
                 "content": {key: choice, **extra}}
        call = uid()
        return [event("tool.execution_start", toolName="ask_user", arguments=args, toolCallId=call),
                event("human_response.recorded", actor="human_response", requestId=uid(),
                      toolCallId=call, response=reply),
                event("tool.execution_complete", toolCallId=call, success=True)]

    def test_restart_once_and_private_state(self):
        initial = [p.read_bytes() for p in (self.intake, self.review)]
        work, revision = self.key
        self.assertEqual(self.cli(), {"eligible": 1, "suppressed": 0})
        self.assertEqual(self.cli("list"), [{"work": work, "revision": revision, "service": "teams"}])
        self.cli("reserve", work, "0" * 64, ok=False)
        decision = self.cli("reserve", *self.key)["decision"]
        self.cli("reserve", *self.key, ok=False)
        self.assertFalse(self.cli("list"))
        self.assertEqual(self.cli("inspect", *self.key), {"state": "reserved", "decision": decision})
        self.cli("reconcile", decision, PRIVATE, ok=False)
        events = self.trace(decision, "B", note="NOTE_MARKER")
        self.write(events)
        self.cli("claim", decision, ok=False)
        self.cli("reconcile", decision, session=uid(), ok=False)
        for _ in range(2):
            self.assertEqual(self.cli("reconcile", decision), {"state": "ready"})
        self.cli("claim", decision, session=uid(), ok=False)
        self.assertEqual(self.cli("claim", decision),
                         {"work": work, "revision": revision, "decision": decision,
                          "session": self.session, "event": events[1]["id"],
                          "choice": "B", "has_note": True})
        self.cli("claim", decision, ok=False)
        self.assertEqual(self.cli("status")["claimed"], 1)
        self.assertEqual(initial, [p.read_bytes() for p in (self.intake, self.review)])
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)
        for text in (PRIVATE, "NOTE_MARKER", CHANNEL, TEAM):
            self.assertNotIn(text.encode(), self.file.read_bytes())

    def test_only_complete_root_host_receipt(self):
        decision = self.cli("reserve", *self.key)["decision"]
        events = self.trace(decision)
        duplicate = self.trace(uid())[1]
        duplicate["data"]["requestId"] = events[1]["data"]["requestId"]
        for invalid in ([], events[:1], events[:2], events[::-1], events + events,
                        events + [duplicate],
                        events[:1] + [event("session.abort")] + events[1:],
                        self.trace(uid()), self.trace(decision, "approve"),
                        self.trace(decision, note="x" * 257), self.trace(decision, extra=PRIVATE)):
            self.write(invalid)
            self.cli("reconcile", decision, ok=False)
        for index, path, value in (
                (0, "data.toolName", "other"), (0, "agentId", uid()),
                (1, "data.parentToolCallId", uid()), (1, "data.actor", "agent"),
                (1, "data.toolCallId", uid()), (1, "data.requestId", "not-a-uuid"),
                (1, "data.response.message", "different"), (1, "data.response.requestedSchema.properties", {}),
                (1, "data.response.responseKind", "approve"), (1, "data.response.declined", True),
                (2, "data.success", False), (2, "data.sessionId", uid()), (2, "data.cancelled", True),
                (2, "timestamp", r.i.utc(self.now - 300))):
            with self.subTest(path=path):
                modified = deepcopy(events)
                node = modified[index]
                *parents, key = path.split(".")
                for name in parents:
                    node = node[name]
                node[key] = value
                self.write(modified)
                self.cli("reconcile", decision, ok=False)
        self.cli("claim", decision, ok=False)
        self.cli("reserve", *self.key, ok=False)
        self.write(self.trace(decision, "defer"))
        self.assertEqual(self.cli("reconcile", decision), {"state": "deferred"})
        self.cli("claim", decision, ok=False)
        self.assertFalse(self.cli("list"))

    def test_live_health_version_scope_and_receipt_rechecked(self):
        decision = self.cli("reserve", *self.key)["decision"]
        events = self.trace(decision)
        self.write(events)
        self.add(1, 1, False)
        self.cli("reconcile", decision, ok=False)  # late event, unchanged latest
        with self.queue:
            self.queue.execute("DELETE FROM events WHERE ref='1'")
        self.cli("reconcile", decision)
        for table, field, value in (
                ("jobs", "version", "0" * 64), ("jobs", "revision", None),
                ("jobs", "due", self.now), ("jobs", "ticket", 99),
                ("candidates", "evidence", "ambiguous"), ("candidates", "status", "uncertain"),
                ("candidates", "coverage", "partial"), ("candidates", "root", "4"),
                ("candidates", "team", uid()), ("candidates", "ref", "3")):
            with self.subTest(field=field):
                saved = self.jobs.execute(f"SELECT {field} FROM {table}").fetchone()[0]
                with self.jobs:
                    self.jobs.execute(f"UPDATE {table} SET {field}=?", (value,))
                self.cli("claim", decision, ok=False)
                with self.jobs:
                    self.jobs.execute(f"UPDATE {table} SET {field}=?", (saved,))
        for source, health, checkpoint in (("teams-channel", "interrupted", self.now),
                                           ("teams-mentions", "ok", self.now - 4000)):
            with self.queue:
                self.queue.execute("UPDATE progress SET health=?,checkpoint=? WHERE source=?",
                                   (health, checkpoint, source))
            self.assertEqual(self.cli()["held"], 1)
            self.cli("claim", decision, ok=False)
            with self.queue:
                self.queue.execute("UPDATE progress SET health='ok',checkpoint=?", (self.now,))
        self.write(events + [events[-1]])
        self.cli("claim", decision, ok=False)
        self.write(self.trace(decision, "B"))
        self.cli("claim", decision, ok=False)
        self.write(events)
        self.add(1, 3, False, True)
        self.cli("claim", decision, ok=False)
        self.refresh()
        self.cli("claim", decision, ok=False)

    def test_single_tag_only_no_mail_or_chat_even_if_pending(self):
        with self.queue:
            self.queue.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)", [
                ("teams", "", CHAT, CHAT, "6", self.now - 10, 1, 0),
                ("mail", "", "", "1" * 16, "2" * 16, self.now - 10, 0, 0)])
        self.add(1, 3)
        self.refresh()
        self.refresh()
        self.assertEqual(self.jobs.execute(
            "SELECT count(*) FROM jobs JOIN candidates USING(work,revision) "
            "WHERE status='pending'").fetchone()[0], 3)
        self.assertFalse(self.cli("list"))
        self.assertEqual(self.cli()["suppressed"], 4)
        for key in self.jobs.execute("SELECT work,revision FROM jobs"):
            self.cli("reserve", *key, ok=False)

    def test_replaced_log_and_superseded_target_cannot_reopen_thread(self):
        self.header["data"]["sessionId"] = uid()
        self.write([])
        self.cli("reserve", *self.key, ok=False)
        self.header["data"]["sessionId"] = self.session
        self.write([])
        decision = self.cli("reserve", *self.key)["decision"]
        self.log.rename(self.log.with_suffix(".old"))
        self.write(self.trace(decision))
        self.cli("reconcile", decision, ok=False)
        with self.queue:
            self.queue.execute("DELETE FROM events")
        self.add(1, 9)
        self.refresh()
        new = self.jobs.execute("SELECT work,revision FROM jobs").fetchone()
        self.assertNotEqual(self.key, new)
        self.assertEqual(self.cli("inspect", *self.key)["state"], "held")
        self.assertFalse(self.cli("list"))
        self.cli("reserve", *new, ok=False)

    def test_concurrent_reserve_and_claim(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            attempts = list(pool.map(lambda _: self.cli("reserve", *self.key, ok=None), range(3)))
            decision, = [a["decision"] for a in attempts if "decision" in a]
            self.write(self.trace(decision))
            self.cli("reconcile", decision)
            claims = list(pool.map(lambda _: self.cli("claim", decision, ok=None), range(3)))
        success, = [a for a in claims if "choice" in a]
        self.assertEqual(success["choice"], "A")
        self.assertFalse(success["has_note"])


if __name__ == "__main__":
    unittest.main()
