import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "browser-guard.py")
spec = importlib.util.spec_from_file_location("browser_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
CFG = guard.load_config()


def decision(tool, args):
    return guard.decide(tool, args, CFG)[0]


class DecideTest(unittest.TestCase):
    def test_denies_corp_hosts_and_subdomains(self):
        for url in (
            "https://teams.microsoft.com/l/channel/x",
            "https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/1",
            "https://dev.azure.com/msazure/One/_git/aks-rp",
            "https://portal.microsofticm.com/imp/v5/incidents/details/1/summary",
            "https://microsoft.sharepoint.com/teams/x",
            "https://msit.powerbi.com/groups/me/reports/x",
            "https://ms.portal.azure.com/#home",
            "https://teams.cloud.microsoft/",
            "https://aznwsdn.kusto.windows.net",
            "https://login.microsoftonline.com/common/oauth2",
            "http://ENG.MS/docs/x",
        ):
            with self.subTest(url=url):
                self.assertEqual(decision("web_fetch", {"url": url}), "deny")

    def test_denies_every_browser_tool_shape(self):
        self.assertEqual(decision("openBrowserPage", {"url": "https://eng.ms/docs"}), "deny")
        self.assertEqual(decision("navigatePage", {"pageId": "p", "url": "https://dev.azure.com/x"}), "deny")
        code = "await page.goto('https://teams.microsoft.com/v2/'); return page.title()"
        self.assertEqual(decision("runPlaywrightCode", {"pageId": "p", "code": code}), "deny")
        self.assertEqual(decision("WebFetch", json.dumps({"url": "https://office.com"})), "deny")
        self.assertEqual(decision("fetch_webpage", {"urls": ["https://github.com", "teams.microsoft.com/l/x"]}), "deny")

    def test_allows_public_and_local_pages(self):
        for url in (
            "https://learn.microsoft.com/en-us/azure/aks/",
            "https://github.com/xuxife/hub",
            "https://docs.github.com/en/copilot",
            "https://raw.githubusercontent.com/a/b/main/c",
            "http://localhost:3000/?next=https://login.microsoftonline.com",
            "http://127.0.0.1:8080",
            "https://code.visualstudio.com/docs",
            "https://status.dev.azure.com/",
            "https://notvisualstudio.com/",
        ):
            with self.subTest(url=url):
                self.assertNotEqual(decision("openBrowserPage", {"url": url}), "deny")
        self.assertIsNone(decision("openBrowserPage", {"url": "file:///home/x/report.html"}))

    def test_non_browser_tools_are_not_inspected(self):
        self.assertIsNone(decision("bash", {"command": "curl https://dev.azure.com/msazure/_apis/projects"}))
        self.assertIsNone(decision("add_artifact_or_reference", {"items": [{"link": "https://msazure.visualstudio.com/x"}]}))
        self.assertIsNone(decision("task", {"prompt": "Work item: https://msazure.visualstudio.com/x"}))
        self.assertIsNone(decision("readPage", {"pageId": "p"}))


class HookTest(unittest.TestCase):
    def run_hook(self, stdin, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "XDG_STATE_HOME": tmp, "COPILOT_BROWSER_GUARD": "enforce", **(env or {})}
            out = subprocess.run([sys.executable, SCRIPT], input=stdin, capture_output=True, text=True, env=env)
            log = os.path.join(tmp, "copilot-browser-guard", "decisions.jsonl")
            lines = []
            if os.path.exists(log):
                with open(log) as fh:
                    lines = fh.read().splitlines()
            return out.returncode, out.stdout.strip(), lines

    def payload(self, tool, args):
        return json.dumps({"sessionId": "s", "timestamp": 1, "cwd": "/", "toolName": tool, "toolArgs": args, "toolCallId": "c"})

    def test_deny_output_and_log_without_url_path(self):
        code, out, log = self.run_hook(self.payload("web_fetch", {"url": "https://teams.microsoft.com/l/secret?x=1"}))
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("amcp teams", result["permissionDecisionReason"])
        self.assertIn("teams.microsoft.com", result["permissionDecisionReason"])
        self.assertEqual(json.loads(log[0])["hosts"], ["teams.microsoft.com"])
        self.assertNotIn("secret", log[0])

    def test_vscode_snake_case_payload(self):
        stdin = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "WebFetch", "tool_input": {"url": "https://dev.azure.com/x"}})
        self.assertEqual(json.loads(self.run_hook(stdin)[1])["permissionDecision"], "deny")

    def test_allowed_call_prints_nothing(self):
        code, out, log = self.run_hook(self.payload("web_fetch", {"url": "https://learn.microsoft.com/"}))
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(json.loads(log[0])["decision"], "allow")

    def test_malformed_input_fails_open(self):
        for stdin in ("not json", "[1, 2]", "", json.dumps({"toolName": "web_fetch", "toolArgs": 42})):
            with self.subTest(stdin=stdin):
                self.assertEqual(self.run_hook(stdin)[:2], (0, ""))

    def test_off_and_shadow_modes_do_not_deny(self):
        stdin = self.payload("openBrowserPage", {"url": "https://teams.microsoft.com"})
        self.assertEqual(self.run_hook(stdin, {"COPILOT_BROWSER_GUARD": "off"}), (0, "", []))
        code, out, log = self.run_hook(stdin, {"COPILOT_BROWSER_GUARD": "shadow"})
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(json.loads(log[0])["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
