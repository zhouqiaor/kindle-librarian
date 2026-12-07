# -*- coding: utf-8 -*-
"""mcp_server 离线单测：fake 流水线 + 内存流，不启动 WorkBuddy、不联网、不发信。"""
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import ConfigError
from mcp_server import (
    SERVER_NAME, TOOL_DELIVER, PROTOCOL_VERSION,
    handle_message, run_stdio, selftest, push_book, main,
)
from pipeline import PipelineResult
from search import Book


class FakePipeline:
    def __init__(self, result=None, raise_exc=None):
        self.queries = []
        self._result = result
        self._raise = raise_exc

    def run(self, query):
        self.queries.append(query)
        if self._raise is not None:
            raise self._raise
        if self._result is not None:
            return self._result
        return PipelineResult(
            True, "done", "已推送",
            book=Book("Sherlock Holmes", "Doyle", "gutenberg",
                      "https://x/1.epub"),
            book_path="/tmp/1.epub")


def ok_result():
    return PipelineResult(
        True, "done", "已推送",
        book=Book("Sherlock Holmes", "Doyle", "gutenberg",
                  "https://x/1.epub"),
        book_path="/tmp/1.epub")


def fail_result():
    return PipelineResult(False, "send", "推送失败", error="535 auth fail")


class TestMcpProtocol(unittest.TestCase):

    def test_initialize_shape(self):
        resp = handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["id"], 1)
        result = resp["result"]
        self.assertEqual(result["protocolVersion"], PROTOCOL_VERSION)
        self.assertEqual(result["serverInfo"]["name"], SERVER_NAME)
        self.assertIn("tools", result["capabilities"])

    def test_initialize_does_not_require_credentials(self):
        # 握手阶段不得触发配置加载（默认 factory 是延迟的，无 .env 也能启动）
        resp = handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            pipeline_factory=None)
        self.assertEqual(resp["result"]["serverInfo"]["name"], SERVER_NAME)

    def test_ping(self):
        resp = handle_message({"jsonrpc": "2.0", "id": 7, "method": "ping"})
        self.assertEqual(resp["result"], {})

    def test_tools_list_exposes_deliver_tool(self):
        resp = handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = resp["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], [TOOL_DELIVER])
        schema = tools[0]["inputSchema"]
        self.assertIn("query", schema["required"])
        self.assertEqual(schema["properties"]["query"]["type"], "string")

    def test_notification_without_id_returns_none(self):
        self.assertIsNone(handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_unknown_method_with_id_is_jsonrpc_error(self):
        resp = handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "shutdown"})
        self.assertEqual(resp["error"]["code"], -32601)

    def test_unknown_tool_is_jsonrpc_error(self):
        resp = handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "nope", "arguments": {}}},
            pipeline_factory=FakePipeline)
        self.assertEqual(resp["error"]["code"], -32601)


class TestMcpToolCall(unittest.TestCase):

    def _call(self, args, factory):
        return handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": TOOL_DELIVER, "arguments": args}},
            pipeline_factory=factory)

    def test_success_path_text_and_flag(self):
        pipe = FakePipeline(ok_result())
        resp = self._call({"query": "sherlock holmes"}, lambda: pipe)
        self.assertNotIn("error", resp)
        result = resp["result"]
        self.assertFalse(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("Sherlock Holmes", text)
        self.assertIn("gutenberg", text)
        self.assertEqual(pipe.queries, ["sherlock holmes"])

    def test_failure_path_is_error_text(self):
        pipe = FakePipeline(fail_result())
        resp = self._call({"query": "bad book"}, lambda: pipe)
        result = resp["result"]
        self.assertTrue(result["isError"])
        self.assertIn("send", result["content"][0]["text"])
        self.assertIn("535", result["content"][0]["text"])

    def test_empty_query_rejected_without_pipeline(self):
        def boom():
            raise AssertionError("空 query 不得构造流水线")
        is_error, text = push_book("   ", boom)
        self.assertTrue(is_error)
        self.assertIn("query", text)

    def test_missing_arguments_defaults_to_empty_query(self):
        resp = self._call({}, lambda: FakePipeline())
        self.assertTrue(resp["result"]["isError"])

    def test_config_error_surfaces_as_tool_error(self):
        pipe = FakePipeline(raise_exc=ConfigError("no password"))
        is_error, text = push_book("x", lambda: pipe)
        self.assertTrue(is_error)
        self.assertIn("配置", text)

    def test_unexpected_exception_surfaces_as_tool_error(self):
        pipe = FakePipeline(raise_exc=RuntimeError("network down"))
        is_error, text = push_book("x", lambda: pipe)
        self.assertTrue(is_error)
        self.assertIn("network down", text)


class TestStdioLoopAndSelftest(unittest.TestCase):

    def test_stdio_end_to_end_with_fake_pipeline(self):
        pipe = FakePipeline()
        lines = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": TOOL_DELIVER,
                                   "arguments": {"query": "pride"}}}),
            'not-json-line',
            "",
        ]) + "\n"
        stdin = io.StringIO(lines)
        stdout = io.StringIO()
        run_stdio(stdin, stdout, pipeline_factory=lambda: pipe)
        responses = [json.loads(ln) for ln in stdout.getvalue().splitlines()]
        self.assertEqual(len(responses), 2)  # 坏行/空行被忽略
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"],
                         SERVER_NAME)
        self.assertFalse(responses[1]["result"]["isError"])
        self.assertEqual(pipe.queries, ["pride"])

    def test_selftest_passes(self):
        self.assertEqual(selftest(), 0)
        self.assertEqual(main(["--selftest"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
