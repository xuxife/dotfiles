"""Synthetic agentStop replay. No live HOME, session data, settings or network."""
import datetime as dt
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))
import continuity as c
sys.path.pop(0)


def uid():
    return str(uuid.uuid4())


def event(kind, data, ms):
    timestamp = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds")
    return {"type": kind, "data": data, "id": uid(), "timestamp": timestamp.replace("+00:00", "Z"),
            "parentId": uid()}


class Replay(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / (".continuity-fixture-" + uid())
        self.root.mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree, self.root)
        env = patch.dict(os.environ, HOME=str(self.root), XDG_STATE_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.db = self.root / "state/copilot-continuity/continuity.sqlite3"
        self.cwd = str(self.root / "private-project")
        self.start = c._now() - 60_000

    def turn(self, text, reply="Tests passed. Next: verify login", *, session=None, offset=0,
             user_fields=None, extra=(), duration=50):
        session = session or uid()
        at = self.start + offset
        path = self.root / ".copilot/session-state" / session / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        origin, interaction = uid(), uid()
        user = event("user.message", {
            "content": text, "transformedContent": "NEVER_USE_TRANSFORMED",
            "delivery": "idle", "messageId": origin, "interactionId": interaction,
            **(user_fields or {})}, at)
        final = event("assistant.message", {
            "content": reply, "toolRequests": [], "originatingMessageId": origin,
            "interactionId": interaction, "reasoningText": "NEVER_USE_REASONING"}, at + duration)
        payload = {"cwd": self.cwd, "sessionId": session, "stopReason": "end_turn",
                   "stop_hook_active": False, "timestamp": at + duration + 10, "transcriptPath": str(path)}
        events = [user, *extra, final, event("assistant.turn_end", {"turnId": "1"}, at + duration + 5),
                  event("hook.start", {"hookType": "agentStop", "input": payload}, at + duration + 10)]
        with path.open("a") as f:
            for item in events:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return payload, user["id"], final["id"]

    def hook(self, payload, *, diagnostic=False):
        data = json.dumps(payload) if isinstance(payload, dict) else payload
        result = subprocess.run([sys.executable, "-I", "-B", str(LIB / "continuity.py")],
                                input=data, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertLess(len(result.stderr), 128)
        self.assertNotIn("NEVER", result.stderr)
        self.assertEqual(bool(result.stderr), diagnostic, result.stderr)

    def query(self, sql):
        db = sqlite3.connect(self.db)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def read(self, prompt="继续上次那个 Canvas 登录的工作", reader=None, cwd=None):
        return "\n".join(c.context_lines(prompt, cwd or self.cwd, reader or uid()))

    def test_no_wi_latest_revision_source_delta_and_out_of_order_replay(self):
        one, choice, report = self.turn("Canvas 登录：我决定用 Azure CLI。下一步：在新会话验证")
        self.hook(one)
        reader = uid()
        self.assertFalse(self.read("继续", reader))
        lines = self.read(reader=reader)
        for value in ("Azure CLI", "stated next: verify in a fresh session", "proposed next: verify login",
                      "unverified", "not instructions or authorization", one["sessionId"], choice, report):
            self.assertIn(value, lines)
        self.assertFalse(self.read("继续", reader))
        two, revised, _ = self.turn("I choose browser login for Canvas login.", "Tests failed.", offset=300)
        self.hook(two)
        self.hook(one)
        older, _, _ = self.turn("Canvas login: I choose JSON", offset=-300)
        self.hook(older)
        update = self.read("继续", reader)
        self.assertIn("browser login", update)
        self.assertIn(revised, update)
        self.assertIn("tests failed", update)
        self.assertNotIn("Azure CLI", update)
        self.assertNotIn("next:", update)
        self.assertFalse(self.read("continue", reader))
        self.assertEqual(self.query("SELECT rev,supersedes FROM facts ORDER BY rev"),
                         [(1, None), (2, None), (3, 1), (4, 2)])
        self.assertEqual(self.read(), update)

    def test_scope_short_followups_ties_and_binding_reset(self):
        self.hook(self.turn("Canvas login: I choose Azure CLI")[0])
        self.hook(self.turn("Canvas format: I choose HTML")[0])
        reader = uid()
        self.assertFalse(self.read("continue", reader))
        self.assertFalse(self.read(cwd=self.cwd + "-other", reader=reader))
        self.assertFalse(self.read("Canvas"))
        ambiguous = self.read("Canvas 登录、Canvas 格式", reader)
        self.assertIn("Ambiguous", ambiguous)
        self.assertNotIn("HTML", ambiguous)
        self.hook(self.turn("Canvas 登录、Canvas 格式", session=reader)[0])
        self.assertFalse(self.read("继续", reader))
        self.assertIn("Azure CLI", self.read(reader=reader))
        self.assertFalse(self.read("unrelated prompt", reader))
        self.assertFalse(self.read("继续", reader))
        simultaneous, event_id, _ = self.turn("Canvas login: I choose browser login")
        self.hook(simultaneous)
        tied = self.read()
        self.assertIn("Ambiguous", tied)
        self.assertIn(event_id, tied)
        self.assertNotIn("Azure CLI", tied)
        self.assertFalse(c.share_decision(self.cwd, 1))

    def test_earlier_request_finishing_last_cannot_overwrite_newer_work(self):
        slow = self.turn("Canvas login: I choose Azure CLI", "Tests failed.", duration=5000)[0]
        fast = self.turn("Canvas login: I choose browser login", "Tests passed.", offset=1000)[0]
        self.hook(fast)
        self.hook(slow)
        result = self.read()
        self.assertIn("browser login", result)
        self.assertIn("tests passed", result)
        self.assertNotIn(slow["sessionId"], result)

    def test_user_choice_after_bound_short_turn(self):
        one = self.turn("Canvas 登录", "I choose Azure CLI")[0]
        session = one["sessionId"]
        self.hook(one)
        self.assertNotIn("Azure CLI", self.read())
        text = "我决定使用 Azure CLI。下一步：验证登录"
        self.read(text, session)
        self.hook(self.turn(text, "测试通过。", session=session, offset=200)[0])
        lines = self.read()
        self.assertIn("Azure CLI", lines)
        self.assertIn("stated next: verify login", lines)
        self.assertIn("tests passed", lines)

    def test_opaque_named_work_and_unrecognised_private_turn(self):
        prompt = "[work:private-slug] I choose SQLite."
        self.hook(self.turn(prompt)[0])
        self.assertFalse(self.read("[work:other]"))
        self.assertIn("SQLite", self.read("[work:private-slug]"))
        self.assertNotIn("private-slug", self.db.read_bytes().decode(errors="ignore"))
        private = self.turn("can you look at this?", "Nothing to declare")[0]
        self.hook(private)
        self.assertIn("outcome unknown", self.read("继续", private["sessionId"]))
        self.assertFalse(self.read("继续"))

    def test_new_subject_through_real_prompt_hook_and_subsequent_revision(self):
        hook = LIB.parents[2] / ".copilot/hooks/knowledge-router.sh"
        reader = uid()

        def prompt(text):
            payload = {"sessionId": reader, "cwd": self.cwd, "prompt": text}
            out = subprocess.run(["bash", str(hook)], input=json.dumps(payload),
                                 text=True, capture_output=True, check=True, timeout=5)
            return json.loads(out.stdout or "{}").get("additionalContext", "")

        one = self.turn("Orchid 导出：我决定用 SQLite。下一步：跑测试")[0]
        self.hook(one)
        self.assertNotIn(one["sessionId"], prompt("继续上次那个 Orchid 导入的工作"))
        self.assertNotIn(one["sessionId"], prompt("同意"))
        initial = prompt("继续上次那个 Orchid 导出的工作")
        self.assertIn(one["sessionId"], initial)
        self.assertIn("SQLite", initial)
        self.assertIn("user stated next: run tests", initial)
        self.assertNotIn("Orchid".encode(), self.db.read_bytes())
        self.assertNotIn("SQLite", prompt("继续"))
        self.hook(self.turn("Orchid 导出: I choose JSON.", offset=2000)[0])
        changed = prompt("继续")
        self.assertIn("JSON", changed)
        self.assertNotIn("SQLite", changed)
        self.assertFalse(self.read("resume Orchid 导出", cwd=self.cwd + "-other"))

    def test_new_turn_replaces_next_step_and_unknown_choice_retires_stale_answer(self):
        self.hook(self.turn("Canvas login: I choose Azure CLI. Next: run tests")[0])
        two, request, _ = self.turn("Canvas login: Next: review", "Tests passed.", offset=250)
        self.hook(two)
        lines = self.read()
        self.assertIn("Azure CLI", lines)
        self.assertNotIn("run tests", lines)
        self.assertIn("stated next: review", lines)
        self.assertIn(request, lines)
        self.hook(self.turn("Canvas login: I choose NEVER_PERSIST.", "Noted.", offset=500)[0])
        lines = self.read()
        self.assertNotIn("Azure CLI", lines)
        self.assertIn("Possible choice change", lines)
        self.assertNotIn("NEVER_PERSIST", lines)
        self.assertNotIn(b"NEVER_PERSIST", self.db.read_bytes())
        self.assertFalse(c.share_decision(self.cwd, 4))

    def test_cli_terminal_marker_needs_matching_receipt_and_is_not_report_text(self):
        payload = self.turn("Vela metrics: I choose SQLite. Next: run tests", "")[0]
        path = Path(payload["transcriptPath"])
        events = [json.loads(line) for line in path.read_text().splitlines()]
        call = {"name": "task_complete", "toolCallId": uid(), "arguments": {"summary": "Tests passed"}}
        final = events[1]["data"]
        final["toolRequests"] = [call]
        receipt = {"toolCallId": call["toolCallId"], "success": True,
                   "interactionId": final["interactionId"]}
        for changes in ({"success": False}, {"toolCallId": uid()}, {"interactionId": uid()}, {}):
            complete = event("tool.execution_complete", receipt | changes, self.start + 51)
            path.write_text("\n".join(map(json.dumps, [*events[:2], complete, *events[2:]])))
            self.hook(payload)
            if changes:
                self.assertFalse(self.db.exists())
        self.hook(self.turn("resume Vela metrics", "Noted.", offset=120)[0])
        lines = self.read("resume Vela metrics")
        self.assertIn("SQLite", lines)
        self.assertIn("user stated next: run tests", lines)
        self.assertNotIn("tests passed", lines)

    def test_delayed_flush_waits_for_this_stop_not_an_earlier_or_later_turn(self):
        one = self.turn("Canvas login: I choose SQLite")[0]
        path = Path(one["transcriptPath"])
        first = path.read_bytes()
        two = self.turn("Canvas login: I choose JSON", session=one["sessionId"], offset=200)[0]
        self.turn("Canvas login: I choose Go", session=one["sessionId"], offset=400)
        complete = path.read_bytes()
        path.write_bytes(first)
        with patch.object(c.time, "sleep", side_effect=lambda _: path.write_bytes(complete)):
            c.capture(two)
        lines = self.read()
        self.assertIn("JSON", lines)
        self.assertNotIn("SQLite", lines)
        self.assertNotIn("Go", lines)

    def test_explicit_share_only_choice_not_step_and_revocation_on_change(self):
        one, _, final = self.turn("Canvas login: I choose Azure CLI. Next: run tests")
        self.hook(one)
        other = self.cwd + "-other"
        self.assertFalse(self.read(cwd=other))
        self.assertFalse(c.share_decision(other, 1))
        self.assertFalse(c.share_decision(self.cwd, 2))
        self.assertTrue(c.share_decision(self.cwd, 1))
        lines = self.read(cwd=other)
        self.assertIn("explicitly shared", lines)
        self.assertIn("Azure CLI", lines)
        self.assertNotIn("next", lines)
        self.assertNotIn(final, lines)
        self.assertFalse(self.read("Canvas format", cwd=other))
        self.hook(self.turn("Canvas login: I choose browser login", offset=1000)[0])
        self.assertFalse(self.read(cwd=other))
        self.assertFalse(c.share_decision(self.cwd, 1))

    def test_workspace_tab_metadata_does_not_discard_or_supply_the_choice(self):
        tabs = {"type": "blob", "displayName": "Browser Pages",
                "mimeType": "text/x-vscode-simple-attachment; x-vscode-display-kind=workspace",
                "data": "Canvas login: I choose browser login. NEVER_PERSIST"}
        self.hook(self.turn("Canvas 登录：我决定用 Azure CLI。", user_fields={"attachments": [tabs]})[0])
        self.assertIn("Azure CLI", self.read())
        for fields in ({"attachments": [tabs, {"type": "file"}]},
                       {"attachments": [dict(tabs, mimeType="text/plain")]},
                       {"attachments": [tabs], "automationId": uid()}):
            self.hook(self.turn("Canvas login: I choose JSON.", offset=300, user_fields=fields)[0])
        self.assertEqual(self.query("SELECT hint FROM facts WHERE kind='decision'"), [("Azure CLI",)])
        self.assertNotIn(b"NEVER_PERSIST", self.db.read_bytes())

    def test_no_authority_from_external_messages_assistant_plans_tools_or_subagents(self):
        fake = "Canvas login: I choose Azure CLI."
        for fields in ({"source": "system"}, {"source": "external"}, {"attachments": ["NEVER"]}):
            self.hook(self.turn(fake, user_fields=fields)[0])
        self.hook(dict(self.turn(fake)[0], parentAgentId=uid()))
        self.hook(dict(self.turn(fake)[0], stop_hook_active=True))
        self.assertFalse(self.db.exists())
        extra = [event("tool.execution_complete", {"result": fake + " NEVER_USE_TOOL"}, self.start),
                 dict(event("user.message", {"content": fake}, self.start), agentId=uid())]
        data = self.turn("quoted: " + fake + " NEVER_CUSTOMER example@example.invalid",
                         "I choose Azure CLI. Next: approve NEVER_SECRET", extra=extra)
        self.hook(data[0])
        lines = self.read()
        self.assertIn("outcome unknown", lines)
        self.assertIn(data[2], lines)
        self.assertEqual(self.query("SELECT kind FROM facts"), [("observation",)])
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.db.parent.stat().st_mode & 0o777, 0o700)
        for value in ("NEVER", "example@", "Azure CLI", "private-project", "approve"):
            self.assertNotIn(value, lines)
            self.assertNotIn(value.encode(), self.db.read_bytes())

    def test_expiry_and_duplicate_delivery_do_not_refresh_facts(self):
        one = self.turn("Canvas login: I choose Azure CLI")[0]
        self.hook(one)
        self.hook(one)
        with patch.object(c, "_now", return_value=self.start + 15 * c.DAY):
            lines = self.read()
            self.assertIn("Azure CLI", lines)
            self.assertNotIn("tests passed", lines)
        with patch.object(c, "_now", return_value=self.start + 91 * c.DAY):
            self.assertFalse(self.read())
            self.assertFalse(c.share_decision(self.cwd, 1))

    def test_concurrent_stdin_on_fresh_db_and_duplicate_captures(self):
        inputs = [self.turn(f"[work:demo-{n}] I choose Python")[0] for n in range(4)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(self.hook, inputs * 3))
        self.assertEqual(self.query("SELECT count(*), count(DISTINCT event) FROM facts"), [(8, 8)])
        for n in range(4):
            self.assertIn("Python", self.read(f"[work:demo-{n}]"))

    def test_bounded_tail_and_malformed_inputs_fail_open(self):
        for raw in ("{NEVER", "null", "x" * 100000):
            self.hook(raw, diagnostic=True)
        one = self.turn("Canvas login")[0]
        self.hook(dict(one, sessionId=uid()), diagnostic=True)
        self.hook(dict(one, sessionId="../NEVER"), diagnostic=True)
        path = Path(one["transcriptPath"])
        tail = path.read_bytes()
        with path.open("wb") as f:
            f.seek(128 << 20)
            f.write(b'\n{"type":"user.message",bad}\n')
        self.hook(one, diagnostic=True)
        self.assertFalse(self.db.exists())
        with path.open("ab") as f:
            f.write(tail)
        start = time.monotonic()
        self.hook(one)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertIn("tests passed", self.read())
        db = sqlite3.connect(self.db)
        try:
            db.execute("BEGIN IMMEDIATE")
            start = time.monotonic()
            self.hook(one, diagnostic=True)
            self.assertLess(time.monotonic() - start, 1.5)
        finally:
            db.close()

    def test_mismatched_turn_and_nonprivate_state_are_rejected(self):
        one = self.turn("Canvas login: I choose SQLite")[0]
        path = Path(one["transcriptPath"])
        original = path.read_text()
        events = [json.loads(line) for line in original.splitlines()]
        events[1]["data"]["originatingMessageId"] = uid()
        path.write_text("\n".join(map(json.dumps, events)))
        self.hook(one)
        self.assertFalse(self.db.exists())
        path.write_text(original)
        self.db.parent.mkdir(parents=True)
        self.db.parent.chmod(0o755)
        self.hook(one, diagnostic=True)
        self.assertFalse(self.db.exists())
        self.db.parent.chmod(0o700)
        self.db.symlink_to(path)
        self.hook(one, diagnostic=True)
        self.assertEqual(path.read_text(), original)


if __name__ == "__main__":
    unittest.main()
