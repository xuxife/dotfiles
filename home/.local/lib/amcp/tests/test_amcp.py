import contextlib
import importlib.machinery
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock


loader = importlib.machinery.SourceFileLoader(
    "amcp", str(pathlib.Path(__file__).resolve().parents[3] / "bin" / "amcp")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
amcp = importlib.util.module_from_spec(spec)
loader.exec_module(amcp)


class AuthDiscoveryTests(unittest.TestCase):
    def test_missing_challenge_scope_uses_resource_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "agency_mcp_atlas_test.log"
            log.write_text("Proxying to: https://example.test/mcp\n")
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps({
                "scopes_supported": [
                    "openid", "api://atlas/access_as_user", "offline_access"
                ]
            }).encode()
            with mock.patch.object(
                amcp.urllib.request, "urlopen", return_value=response
            ):
                url, scope, _ = amcp._discover_remote_config(
                    "atlas", [f"Log directory: {directory}"]
                )
            self.assertEqual(url, "https://example.test/mcp")
            self.assertEqual(scope, "api://atlas/access_as_user")

    def test_cached_mail_uses_explicit_permission_and_agent365_client(self):
        cached = {"mail": {
            "url": "https://example.test/mail",
            "scope": "https://example.test/mail/.default",
            "client_id": amcp.AZURE_CLI_CLIENT_ID,
        }}
        with (
            mock.patch.object(amcp, "_load_header_cache", return_value=cached),
            mock.patch.object(amcp, "_save_header_cache"),
            mock.patch.object(
                amcp, "azureauth_token", return_value=("token", amcp.AGENT365_CLIENT_ID)
            ) as mint,
            mock.patch.object(amcp, "http_mcp_call", return_value={"tools": []}),
        ):
            amcp.header_auth_fallback("mail", None, {}, [])
        mint.assert_called_once_with(
            "https://example.test/mail/McpServers.Mail.All",
            client_id=amcp.AGENT365_CLIENT_ID,
        )

    def test_cached_non_agent365_server_keeps_its_scope(self):
        cached = {"icm": {
            "url": "https://example.test/icm", "scope": "api://icm/read",
            "client_id": "original-client",
        }}
        with (
            mock.patch.object(amcp, "_load_header_cache", return_value=cached),
            mock.patch.object(amcp, "_save_header_cache"),
            mock.patch.object(
                amcp, "azureauth_token", return_value=("token", "original-client")
            ) as mint,
            mock.patch.object(amcp, "http_mcp_call", return_value={"tools": []}),
        ):
            amcp.header_auth_fallback("icm", None, {}, [])
        mint.assert_called_once_with("api://icm/read", client_id="original-client")


class ExitStatusTests(unittest.TestCase):
    def invoke(self, result, mode="tools"):
        argv = ["amcp", mode, "test-server"]
        if mode == "call":
            argv += ["health", "{}"]
        with (
            mock.patch.object(amcp.sys, "argv", argv),
            mock.patch.object(amcp, "_load_header_cache", return_value={}),
            mock.patch.object(amcp, "heal_agent365_scope"),
            mock.patch.object(amcp, "run_one", return_value=result),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            try:
                amcp.main()
            except SystemExit as error:
                return error.code, output.getvalue()
        return 0, output.getvalue()

    def test_jsonrpc_error_exits_nonzero_and_preserves_error(self):
        result = {"error": {"code": -32000, "message": "Service unavailable"}}
        code, output = self.invoke(result)
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(output), result)

    def test_http_error_exits_nonzero(self):
        code, _ = self.invoke({"error": "http 403 on initialize"})
        self.assertNotEqual(code, 0)

    def test_tool_error_exits_nonzero(self):
        code, _ = self.invoke({"isError": True, "content": []}, mode="call")
        self.assertNotEqual(code, 0)

    def test_successful_tools_still_print_summary(self):
        code, output = self.invoke({"tools": [{"name": "health"}]})
        self.assertEqual(code, 0)
        self.assertIn("# 1 tools", output)


class SessionTests(unittest.TestCase):
    def test_http_call_discovers_tools_in_the_same_session(self):
        replies = [
            (200, [{"id": 1, "result": {"capabilities": {}}}], "session"),
            (202, [], None),
            (200, [{"id": 3, "result": {"tools": [{"name": "health"}]}}], None),
            (200, [{"id": 2, "result": {"content": []}}], None),
        ]
        with mock.patch.object(amcp, "_http_post", side_effect=replies) as post:
            result = amcp.http_mcp_call("https://example.test/mcp", "token", "health", {})
        self.assertEqual(result, {"content": []})
        self.assertEqual(
            [call.args[2]["method"] for call in post.call_args_list],
            ["initialize", "notifications/initialized", "tools/list", "tools/call"],
        )
        for call in post.call_args_list[1:]:
            self.assertEqual(call.kwargs["session_id"], "session")

    def test_http_notification_failure_does_not_call_tool(self):
        replies = [
            (200, [{"id": 1, "result": {"capabilities": {}}}], "session"),
            (400, [{"error": {"message": "Server not initialized"}}], None),
        ]
        with mock.patch.object(amcp, "_http_post", side_effect=replies) as post:
            result = amcp.http_mcp_call("https://example.test/mcp", "token", "health", {})
        self.assertIn("error", result)
        self.assertEqual(post.call_count, 2)

    def test_stdio_call_discovers_tools_in_the_same_session(self):
        server = """
import json, sys
discovered = False
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if "id" not in request:
        continue
    response = {"jsonrpc": "2.0", "id": request["id"]}
    if method == "initialize":
        response["result"] = {"protocolVersion": "2024-11-05", "capabilities": {}}
    elif method == "tools/list":
        discovered = True
        response["result"] = {"tools": [{"name": "health"}]}
    elif discovered:
        response["result"] = {"content": [{"type": "text", "text": "healthy"}]}
    else:
        response["error"] = {"code": -32602, "message": "call tools/list first"}
    print(json.dumps(response), flush=True)
"""
        result = amcp.run_one(
            "graph", [], "health", {}, timeout=5, init_wait=1,
            argv=[amcp.sys.executable, "-u", "-c", server],
        )
        self.assertNotIn("error", result)
        self.assertEqual(result["content"][0]["text"], "healthy")


class AsiTests(unittest.TestCase):
    def test_discovers_allowed_tools_with_upstream_schema(self):
        read = {"name": "get_content", "inputSchema": {"type": "object"}}
        with mock.patch.object(amcp, "run_one", return_value={
            "tools": [read, {"name": "kusto_execute"}, {"name": "publish_content"}],
        }) as run:
            self.assertEqual(amcp.asi_call(None, {}, []), {"tools": [read]})
        run.assert_called_once_with(
            "asi", [], None, {}, argv=[str(pathlib.Path.home() / ".aks/bin/asi"), "mcp", "start"],
        )

    def test_disallowed_tool_and_passthrough_do_not_start_server(self):
        with mock.patch.object(amcp, "run_one") as run:
            self.assertEqual(amcp.asi_call("kusto_execute", {}, [])["error"], "asi-unsupported-tool")
            self.assertEqual(amcp.asi_call("get_schema", {}, ["--http"])["error"], "asi-unsupported-options")
        run.assert_not_called()

    def test_missing_launcher_reports_an_install_hint(self):
        with mock.patch.object(amcp, "run_one", side_effect=FileNotFoundError("missing launcher")):
            result = amcp.asi_call("get_schema", {}, [])
        self.assertEqual(result["error"], "asi-start-failed")
        self.assertIn("AKS Agent Harness", result["hint"])


if __name__ == "__main__":
    unittest.main()
