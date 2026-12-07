# -*- coding: utf-8 -*-
"""mcp_librarian_server 离线单测：fake 工具执行器，不联网、不发信、不碰真实凭据。"""
import io
import json
import os
import sys
import unittest
from unittest import mock

CLOUD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "workbuddy_cloud")
sys.path.insert(0, CLOUD)

import mcp_librarian_server as mcp  # noqa: E402


class TestMcpProtocol(unittest.TestCase):

    def test_initialize(self):
        resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(resp["result"]["serverInfo"]["name"], mcp.SERVER_NAME)
        self.assertEqual(resp["result"]["serverInfo"]["name"], "kindle-librarian")
        self.assertEqual(resp["result"]["protocolVersion"], mcp.PROTOCOL_VERSION)

    def test_ping_and_notification(self):
        self.assertEqual(mcp.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "ping"})["result"], {})
        self.assertIsNone(mcp.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tools_lists_search_and_deliver(self):
        resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = resp["result"]["tools"]
        self.assertEqual([t["name"] for t in tools],
                         [mcp.SEARCH_TOOL, mcp.DELIVER_TOOL])
        for tool in tools:
            self.assertIn("query", tool["inputSchema"]["required"])

    def test_unknown_tool_and_method(self):
        resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "nope", "arguments": {}}})
        self.assertEqual(resp["error"]["code"], -32601)
        resp2 = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "shutdown"})
        self.assertEqual(resp2["error"]["code"], -32601)

    def test_tool_call_uses_injected_executor(self):
        def fake(tool_name, args):
            self.assertEqual(tool_name, mcp.DELIVER_TOOL)
            self.assertEqual(args, {"query": "pride"})
            return False, "✅ ok"
        resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": mcp.DELIVER_TOOL,
                        "arguments": {"query": "pride"}}},
            tool_executor=fake)
        self.assertFalse(resp["result"]["isError"])
        self.assertIn("ok", resp["result"]["content"][0]["text"])

    def test_empty_query_via_real_executors(self):
        is_error, text = mcp.execute_search({"query": "  "})
        self.assertTrue(is_error)
        self.assertIn("query", text)
        is_error, text = mcp.execute_deliver({"query": "  "})
        self.assertTrue(is_error)
        self.assertIn("query", text)


class TestSearchTool(unittest.TestCase):

    def test_search_returns_title_and_url_without_credentials(self):
        import librarian
        with mock.patch.object(librarian, "search",
                               return_value=("Title", "http://x/1.epub.noimages")):
            is_error, text = mcp.execute_search({"query": "sherlock"})
        self.assertFalse(is_error)
        self.assertIn("Title", text)
        self.assertIn("http://x/1.epub.noimages", text)

    def test_search_push_error_surfaces_as_tool_error(self):
        import librarian
        with mock.patch.object(librarian, "search",
                               side_effect=librarian.PushError("Gutenberg 未找到")):
            is_error, text = mcp.execute_search({"query": "zzz"})
        self.assertTrue(is_error)
        self.assertIn("Gutenberg", text)


class TestDeliverTool(unittest.TestCase):

    def test_missing_credentials_reported(self):
        import librarian
        with mock.patch.object(librarian, "config",
                               return_value=("", "", "", "h", 465)):
            is_error, text = mcp.execute_deliver({"query": "x"})
        self.assertTrue(is_error)
        self.assertIn("KINDLE_SMTP_USER", text)

    def test_success_path_with_faked_librarian(self):
        import librarian
        env = ("u", "p", "a@kindle.com", "smtp.126.com", 465)
        calls = []
        with mock.patch.object(librarian, "config", return_value=env), \
             mock.patch.object(librarian, "search",
                               return_value=("Title", "http://x")), \
             mock.patch.object(librarian, "download",
                               side_effect=lambda u, p: calls.append(("d", p))), \
             mock.patch.object(librarian, "deliver",
                               side_effect=lambda *a: calls.append(("s", a))):
            is_error, text = mcp.execute_deliver({"query": "sherlock"})
        self.assertFalse(is_error)
        self.assertIn("Title", text)
        self.assertEqual([c[0] for c in calls], ["d", "s"])

    def test_push_error_surfaces_as_tool_error(self):
        import librarian
        with mock.patch.object(
                librarian, "config",
                return_value=("u", "p", "a", "h", 465)), \
             mock.patch.object(
                librarian, "search",
                side_effect=librarian.PushError("Gutenberg 未找到")):
            is_error, text = mcp.execute_deliver({"query": "zzz"})
        self.assertTrue(is_error)
        self.assertIn("Gutenberg", text)


class TestStdioAndSelftest(unittest.TestCase):

    def test_stdio_loop_ignores_bad_lines(self):
        stdin = io.StringIO("\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            "garbage",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]) + "\n")
        stdout = io.StringIO()
        mcp.run_stdio(stdin, stdout,
                      tool_executor=lambda n, a: (False, "ok"))
        lines = [json.loads(ln) for ln in stdout.getvalue().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"],
                         mcp.SERVER_NAME)

    def test_selftest(self):
        self.assertEqual(mcp.selftest(), 0)
        self.assertEqual(mcp.main(["--selftest"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
