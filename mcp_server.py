# -*- coding: utf-8 -*-
"""WorkBuddy MCP 入口：不经过微信，对话里一句话直接把书推到 Kindle。

链路：WorkBuddy 对话 -> MCP 工具 deliver_book_to_kindle -> BookPipeline
（Gutenberg 搜索/下载 -> SMTP 直推 Kindle），全程不启动微信、不做 UIA/OCR。

协议：stdio + 行分隔 JSON-RPC（MCP 2024-11-05），纯标准库实现、零第三方依赖，
与本机 ~/.workbuddy/connectors/weknora_mcp_server.py 同型（WorkBuddy 已验证可加载）。
敏感凭据只从本目录 .env / 环境变量读取，本文件与 mcp.json 均不得出现密钥。

注册：在 ~/.workbuddy/mcp.json 的 mcpServers 增加
  "kindle-librarian": {
    "command": "<python.exe>",
    "args": ["<本文件绝对路径>"]
  }
重启 WorkBuddy 并在连接器管理页信任后，对话中说「把 sherlock holmes 推到我的 Kindle」即可。

自检：python mcp_server.py --selftest   （只跑协议握手，不联网不发信）
"""
from __future__ import annotations

import io
import json
import logging
import os
import sys

from config import ConfigError, load_config
from pipeline import BookPipeline, PipelineResult

logger = logging.getLogger("kindle-librarian.mcp")

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "kindle-librarian"
SERVER_VERSION = "1.0.0"
TOOL_DELIVER = "deliver_book_to_kindle"

TOOLS = [
    {
        "name": TOOL_DELIVER,
        "description": (
            "按书名/关键词搜索公版电子书（EPUB）并推送到用户预先配置的 Kindle 个人文档"
            "邮箱。用户说「把某本书发到我的 Kindle / 推书 / 发书」时调用。"
            "成功返回书名、来源与本地文件路径；失败返回所处阶段与错误原因。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "书名或检索关键词，例如 sherlock holmes",
                },
            },
            "required": ["query"],
        },
    },
]


def load_project_dotenv() -> None:
    """加载本目录 .env（与 app.load_dotenv 同逻辑；此处独立实现以避免导入 wx_uia）。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def default_pipeline_factory() -> BookPipeline:
    """生产装配：首次调用时加载 .env 并构造真实流水线（延迟构造，导入本模块不需要凭据）。"""
    load_project_dotenv()
    config = load_config()
    return BookPipeline(config, convert_book=False)


def format_result(result: PipelineResult) -> tuple[bool, str]:
    """把流水线结果转成 (is_error, 给用户看的中文文本)。"""
    if result.success:
        title = result.book.title if result.book else "(未知书名)"
        source = result.book.source if result.book else "未知来源"
        return False, "✅ 已推送至 Kindle：《%s》\n来源：%s\n本地文件：%s" % (
            title, source, result.book_path or "(未保留)")
    return True, "❌ %s 阶段失败：%s" % (
        result.stage, result.error or result.message)


def push_book(query: str, pipeline_factory) -> tuple[bool, str]:
    """工具执行 seam：纯输入输出，pipeline_factory 可注入 fake，离线可测。"""
    query = (query or "").strip()
    if not query:
        return True, "query 不能为空：请提供书名或检索关键词"
    try:
        pipeline = pipeline_factory()
        result = pipeline.run(query)
    except ConfigError as exc:
        return True, "配置缺失/非法（检查 .env 的 SMTP 与 Kindle 配置）：%s" % exc
    except Exception as exc:  # 工具异常必须以 isError 返回，不能打断 JSON-RPC 通道
        logger.exception("push_book 执行异常")
        return True, "推书执行异常：%r" % exc
    return format_result(result)


def _text(text: str, is_error: bool) -> dict:
    return {
        "content": [{"type": "text", "text": str(text)}],
        "isError": bool(is_error),
    }


def handle_message(msg: dict, pipeline_factory=None) -> dict | None:
    """处理一条 JSON-RPC 消息；通知类（无 id）与未知通知返回 None（不应答）。"""
    factory = pipeline_factory or default_pipeline_factory
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": mid,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        if name != TOOL_DELIVER:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601, "message": "unknown tool: %s" % name}}
        args = params.get("arguments") or {}
        is_error, text = push_book(args.get("query", ""), factory)
        return {"jsonrpc": "2.0", "id": mid, "result": _text(text, is_error)}
    if mid is None:
        return None  # notifications/initialized 等无 id 通知：静默忽略
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def _send(stdout, obj: dict) -> None:
    stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    stdout.flush()


def run_stdio(stdin, stdout, pipeline_factory=None) -> None:
    """stdio 事件循环（流可注入，便于端到端协议测试）。"""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_message(msg, pipeline_factory)
        if resp is not None:
            _send(stdout, resp)


def selftest() -> int:
    """协议握手自检：initialize + tools/list + 空 query 校验，不联网不发信。"""
    class _ProbeFactory:
        def __call__(self):
            raise AssertionError("自检不应构造真实流水线")

    init = handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": PROTOCOL_VERSION}}, _ProbeFactory())
    assert init["result"]["serverInfo"]["name"] == SERVER_NAME
    listed = handle_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, _ProbeFactory())
    names = [t["name"] for t in listed["result"]["tools"]]
    assert TOOL_DELIVER in names
    bad = handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": TOOL_DELIVER, "arguments": {"query": "  "}}},
        _ProbeFactory())
    assert bad["result"]["isError"] is True
    print("mcp selftest OK: initialize/tools/list/validation")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr)  # stdout 是 JSON-RPC 专用通道，日志一律走 stderr
    argv = argv if argv is not None else sys.argv[1:]
    if "--selftest" in argv:
        return selftest()
    run_stdio(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
