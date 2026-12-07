#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 MCP stdio 服务器（WorkBuddy 市场 uvx 分发形态）。

把 librarian.py 的能力包成两个 MCP 工具，仅用 Python 标准库
（JSON-RPC over stdio，MCP 2024-11-05），可作为 PyPI 包通过
`uvx --from kindle-librarian kindle-librarian-mcp` 启动，
与 WorkBuddy 连接器市场里 zwcad-mcp 的 uvx stdio 形态同构。

工具：
  search_books(query)          只查资源：返回命中书名与 EPUB 直链，无需凭据、不发信
  deliver_book_to_kindle(query) 全流程：查书 → 下载校验 → SMTP 直推 Kindle
凭据只从环境变量读（市场 token-schema 表单注入），本文件不含任何密钥：
  KINDLE_SMTP_USER / KINDLE_SMTP_PASSWORD / KINDLE_ADDRESS
自检：python mcp_librarian_server.py --selftest（协议握手，不联网不发信）
"""
from __future__ import annotations

import json
import logging
import sys
import tempfile

import librarian

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "kindle-librarian"
SERVER_VERSION = "0.1.0"
SEARCH_TOOL = "search_books"
DELIVER_TOOL = "deliver_book_to_kindle"

_QUERY_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string",
                  "description": "书名或检索关键词，例如 sherlock holmes"},
    },
    "required": ["query"],
}

TOOLS = [
    {
        "name": SEARCH_TOOL,
        "description": (
            "按书名/关键词搜索 Gutenberg 公版书资源（EPUB），返回命中书名与稳定 "
            "EPUB 直链。只查询不下载、不发信，不需要任何凭据。"
            "用户说「查/找某书有什么资源」时调用。"
        ),
        "inputSchema": _QUERY_SCHEMA,
    },
    {
        "name": DELIVER_TOOL,
        "description": (
            "按书名/关键词搜索 Gutenberg 公版书（EPUB），下载校验后通过 SMTP 直推到 "
            "用户的 Kindle 个人文档邮箱（查书→获取→投递全流程）。"
            "用户说「把某书推到 Kindle / 发书」时调用。成功返回书名与来源；失败返回阶段与原因。"
        ),
        "inputSchema": _QUERY_SCHEMA,
    },
]


def _text(text: str, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": str(text)}],
            "isError": bool(is_error)}


def execute_search(args: dict) -> tuple[bool, str]:
    """资源发现：只跑 OPDS 检索，不触碰凭据与 SMTP。"""
    query = (args.get("query") or "").strip()
    if not query:
        return True, "query 不能为空：请提供书名或检索关键词"
    try:
        title, url = librarian.search(query)
        return False, "🔎 命中：《%s》\n%s" % (title, url)
    except librarian.PushError as exc:
        return True, "❌ %s" % exc
    except Exception as exc:  # 工具异常以 isError 返回，不打断 JSON-RPC 通道
        logging.getLogger("kindle-librarian.mcp").exception("search tool error")
        return True, "❌ 查书执行异常：%r" % exc


def execute_deliver(args: dict) -> tuple[bool, str]:
    """全流程投递：凭据检查 → 查书 → 下载 → SMTP 发送。"""
    query = (args.get("query") or "").strip()
    if not query:
        return True, "query 不能为空：请提供书名或检索关键词"
    try:
        user, password, address, host, port = librarian.config()
        missing = [n for n, v in (("KINDLE_SMTP_USER", user),
                                  ("KINDLE_SMTP_PASSWORD", password),
                                  ("KINDLE_ADDRESS", address)) if not v]
        if missing:
            return True, "缺少凭据环境变量: %s（应通过连接器凭据表单注入）" % ", ".join(missing)
        title, url = librarian.search(query)
        with tempfile.TemporaryDirectory() as workdir:
            path = workdir + "/book.epub"
            librarian.download(url, path)
            librarian.deliver(user, password, address, host, port, title, path)
        return False, "✅ 已推送至 Kindle：《%s》 来源：gutenberg" % title
    except librarian.PushError as exc:
        return True, "❌ %s" % exc
    except Exception as exc:  # 工具异常以 isError 返回，不打断 JSON-RPC 通道
        logging.getLogger("kindle-librarian.mcp").exception("deliver tool error")
        return True, "❌ 推书执行异常：%r" % exc


def execute_tool(tool_name: str, args: dict) -> tuple[bool, str]:
    """工具分发 seam：fake 执行器即可离线测试，不启动 stdio。"""
    if tool_name == SEARCH_TOOL:
        return execute_search(args)
    if tool_name == DELIVER_TOOL:
        return execute_deliver(args)
    return True, "unknown tool: %s" % tool_name


def handle_message(msg: dict, tool_executor=execute_tool) -> dict | None:
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        if name not in (SEARCH_TOOL, DELIVER_TOOL):
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601,
                              "message": "unknown tool: %s" % name}}
        is_error, text = tool_executor(name, params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": mid, "result": _text(text, is_error)}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def run_stdio(stdin, stdout, tool_executor=execute_tool) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_message(msg, tool_executor)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()


def selftest() -> int:
    init = handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["serverInfo"]["name"] == SERVER_NAME
    listed = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [t["name"] for t in listed["result"]["tools"]] == [SEARCH_TOOL, DELIVER_TOOL]
    for tool in (SEARCH_TOOL, DELIVER_TOOL):
        bad = handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": tool, "arguments": {}}})
        assert bad["result"]["isError"] is True
    unknown = handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                              "params": {"name": "nope", "arguments": {}}})
    assert unknown["error"]["code"] == -32601
    print("mcp selftest OK: initialize/tools/list/validation")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    argv = argv if argv is not None else sys.argv[1:]
    if "--selftest" in argv:
        return selftest()
    run_stdio(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
