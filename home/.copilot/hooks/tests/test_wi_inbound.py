import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "wi-inbound.py")
spec = importlib.util.spec_from_file_location("wi_inbound", SCRIPT)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

URL = "https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/"


def user(text):
    return {"type": "user.message", "data": {"content": text}}


def tool(cmd):
    return {"type": "tool.execution_start", "data": {"toolName": "bash", "arguments": {"command": cmd}}}


CACHE = {
    "fetched_at": 0, "title": "Fix GC", "state": "Active", "status": "Status 2026-12-23: waiting on PR",
    "comments": [
        {"id": 30, "date": "2026-12-23T02:00:00Z", "by": "Alice", "text": "use plan B"},
        {"id": 20, "date": "2026-12-22T02:00:00Z", "by": "Bob", "text": "older"},
    ],
}


class BindingTest(unittest.TestCase):
    def test_url_in_user_message_and_wit_write_bind_newest_first(self):
        events = [user(f"work item: {URL}41000001"),
                  tool(f"curl -X PATCH https://dev.azure.com/msazure/_apis/wit/workItems/41000002 -d @p.json")]
        self.assertEqual(hook.bound_ids("next", events), ["41000002", "41000001"])

    def test_prose_mention_does_not_bind(self):
        self.assertEqual(hook.bound_ids("see WI 41000001 and Task 41000002", []), [])

    def test_prompt_wins_and_caps_at_two(self):
        events = [user(f"{URL}41000001 {URL}41000002")]
        self.assertEqual(hook.bound_ids(f"{URL}41000003", events), ["41000003", "41000002"])


class RenderTest(unittest.TestCase):
    def test_first_view_shows_status_and_newest_comment_only(self):
        lines, seen = hook.render("41000001", CACHE, {})
        self.assertIn("waiting on PR", lines[0])
        self.assertEqual(len(lines), 2)
        self.assertIn("Alice", lines[1])
        self.assertEqual(seen["comment"], 30)

    def test_nothing_new_is_silent_and_new_comment_gets_header(self):
        _, seen = hook.render("41000001", CACHE, {})
        self.assertEqual(hook.render("41000001", CACHE, seen)[0], [])
        newer = dict(CACHE, comments=[{"id": 40, "date": "2026-12-23T03:00:00Z", "by": "Carol", "text": "done"}] + CACHE["comments"])
        lines, _ = hook.render("41000001", newer, seen)
        self.assertTrue(lines[0].startswith("WI 41000001 [Active]"))
        self.assertIn("Carol", lines[1])
        self.assertEqual(len(lines), 2)

    def test_status_line_prefers_status_paragraph(self):
        desc = "<h2>Objective</h2><p>long</p><p><b>Status 2026-12-23</b>: PR &amp; build green</p>"
        self.assertEqual(hook.status_line(desc), "Status 2026-12-23: PR & build green")


class MainTest(unittest.TestCase):
    def run_hook(self, state, payload):
        env = dict(os.environ, XDG_STATE_HOME=state)
        return subprocess.run([sys.executable, SCRIPT], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=20)

    def test_injects_from_cache_then_stays_quiet_and_skips_subagents(self):
        with tempfile.TemporaryDirectory() as state:
            cache = os.path.join(state, "copilot-wi-inbound", "cache")
            os.makedirs(cache)
            with open(os.path.join(cache, "41000001.json"), "w") as fh:
                json.dump(dict(CACHE, fetched_at=time.time()), fh)
            payload = {"sessionId": "s1", "transcriptPath": "/nonexistent", "prompt": f"go {URL}41000001"}
            out = json.loads(self.run_hook(state, payload).stdout)["additionalContext"]
            self.assertIn("use plan B", out)
            self.assertEqual(self.run_hook(state, payload).stdout, "")
            sub = dict(payload, sessionId="s2", parentAgentId="p")
            self.assertEqual(self.run_hook(state, sub).stdout, "")


if __name__ == "__main__":
    unittest.main()
