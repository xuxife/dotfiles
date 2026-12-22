import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "sync-gate.py")
spec = importlib.util.spec_from_file_location("sync_gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def user(text):
    return {"type": "user.message", "data": {"content": text}}


def tool(cmd, call_id="c1", name="bash"):
    return {"type": "tool.execution_start", "data": {"toolName": name, "toolCallId": call_id, "arguments": {"command": cmd}}}


WI = "please handle https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/41065549"
PR = "az repos pr create --repository aks-rp --source-branch x --title t"
COMMENT = "curl -X POST https://msazure.visualstudio.com/CloudNativeCompute/_apis/wit/workItems/41065549/comments -d @c.json"


class DecideTest(unittest.TestCase):
    def test_pr_without_sync_blocks_and_names_work_item(self):
        reason, ids, _ = gate.decide({}, [user(WI), user("open the PR"), tool(PR)], set())
        self.assertIn("41065549", reason)
        self.assertEqual(ids, ["c1"])

    def test_pr_with_sync_in_same_turn_passes(self):
        reason, _, _ = gate.decide({}, [user(WI), user("go"), tool(PR), tool(COMMENT, "c2")], set())
        self.assertIsNone(reason)

    def test_read_only_work_item_call_is_not_a_sync(self):
        read = "curl https://msazure.visualstudio.com/_apis/wit/workitems/41065549?api-version=7.1"
        reason, _, _ = gate.decide({}, [user(WI), user("go"), tool(PR), tool(read, "c2")], set())
        self.assertIsNotNone(reason)

    def test_milestone_in_earlier_turn_is_ignored(self):
        reason, _, _ = gate.decide({}, [user(WI), tool(PR), user("next thing"), tool("ls", "c2")], set())
        self.assertIsNone(reason)

    def test_already_enforced_call_is_not_blocked_again(self):
        reason, _, _ = gate.decide({}, [user(WI), user("go"), tool(PR)], {"c1"})
        self.assertIsNone(reason)

    def test_github_pr_without_work_item_passes(self):
        reason, _, _ = gate.decide({}, [user("tweak dotfiles"), tool("gh pr create --fill")], set())
        self.assertIsNone(reason)

    def test_pr_without_bound_work_item_only_logs(self):
        reason, ids, _ = gate.decide({}, [user("fix the flake"), tool(PR)], set())
        self.assertIsNone(reason)
        self.assertEqual(ids, ["c1"])

    def test_most_recent_work_item_is_named_first(self):
        old = "earlier: _workitems/edit/11111111"
        reason, _, _ = gate.decide({}, [user(old), user(WI), user("go"), tool(PR)], set())
        self.assertIn("41065549, 11111111", reason)


class HookTest(unittest.TestCase):
    def run_hook(self, payload, events):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "events.jsonl")
            with open(path, "w") as fh:
                fh.write("\n".join(json.dumps(e) for e in events))
            payload = {"sessionId": "s", "transcriptPath": path, **payload}
            env = {**os.environ, "XDG_STATE_HOME": tmp, "COPILOT_SYNC_GATE": "enforce"}
            out = subprocess.run([sys.executable, SCRIPT], input=json.dumps(payload), capture_output=True, text=True, env=env)
            return out.stdout.strip()

    def test_blocks_root_agent(self):
        out = json.loads(self.run_hook({}, [user(WI), user("go"), tool(PR)]))
        self.assertEqual(out["decision"], "block")

    def test_never_blocks_subagent_or_forced_continuation(self):
        events = [user(WI), user("go"), tool(PR)]
        self.assertEqual(self.run_hook({"parentAgentId": "p"}, events), "")
        self.assertEqual(self.run_hook({"stop_hook_active": True}, events), "")


if __name__ == "__main__":
    unittest.main()
