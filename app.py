# -*- coding: utf-8 -*-
"""kindle-librarian 机器人入口：微信 PC 客户端 UIA 轮询 + 查书流水线。

架构：
  微信 4.x 客户端（文件传输助手为默认靶心）
    -> wx_uia.WeChatClient 轮询可见消息
    -> 本模块纯逻辑层去重/指令解析
    -> pipeline.BookPipeline（默认 EPUB 直推 Kindle）
    -> 回写微信消息

用法：
  python -X utf8 app.py              # 启动轮询（需 PC 微信已登录）
  python -X utf8 app.py --probe      # 导出聊天页控件树后退出，校准消息选择器
  python -X utf8 app.py --once       # 处理一轮新消息后退出（集成测试用）
配置走环境变量（可用同目录 .env，.env 已 gitignore）：
  KINDLE_SMTP_USER / KINDLE_SMTP_PASSWORD / KINDLE_ADDRESS
  WX_TARGET_CHAT（默认 文件传输助手）/ WX_POLL_INTERVAL（默认 5 秒）
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import time
from collections import deque
from dataclasses import dataclass, field

from config import load_config
from pipeline import BookPipeline
from wx_uia import WeChatClient, WxMessage, WxLoggedOut, WxUiaError

logger = logging.getLogger("kindle-librarian.app")

HELP_TEXT = (
    "kindle-librarian 用法：\n"
    "直接发送书名/关键词（英文公版书效果最佳，如 sherlock holmes）\n"
    "/ping 健康检查  /help 本帮助"
)
MAX_SEEN = 200


def load_dotenv(path: str = ".env") -> None:
    """极简 .env 解析（KEY=VALUE，# 注释，可选引号），不引入第三方依赖。"""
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


def parse_query(text: str) -> tuple[str, str]:
    """把消息文本解析为 (kind, payload)。"""
    text = (text or "").strip()
    if not text:
        return ("empty", "")
    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        if cmd in ("/ping",):
            return ("ping", arg)
        if cmd in ("/help", "/h", "/?"):
            return ("help", arg)
        return ("unknown", cmd)
    return ("book", text)


@dataclass
class BotState:
    """去重状态：seen=已处理消息签名，sent=机器人自己发出的文本（防自激）。"""
    seen: deque = field(default_factory=lambda: deque(maxlen=MAX_SEEN))
    sent: set = field(default_factory=set)
    primed: bool = False

    @staticmethod
    def signature(msg: WxMessage) -> str:
        return "%s|%s" % (int(msg.is_self_side), msg.text)

    def is_new(self, msg: WxMessage) -> bool:
        sig = self.signature(msg)
        if sig in self.seen or msg.text in self.sent:
            return False
        self.seen.append(sig)
        return True

    def remember_sent(self, text: str) -> None:
        self.sent.add(text)
        if len(self.sent) > MAX_SEEN:
            self.sent.clear()


class WeChatKindleBot:
    """编排器。client/pipeline 均可注入 fake 做离线测试。"""

    def __init__(self, client: WeChatClient, pipeline: BookPipeline,
                 state: BotState | None = None):
        self.client = client
        self.pipeline = pipeline
        self.state = state or BotState()

    def _reply(self, text: str) -> None:
        self.client.send_text(text)
        self.state.remember_sent(text)

    def handle_messages(self, messages: list[WxMessage]) -> list[str]:
        """处理一轮消息，返回实际发出的回复文本（纯逻辑，便于测试）。"""
        if not self.state.primed:
            # 首轮只建立基线，不处理历史消息
            for m in messages:
                self.state.seen.append(self.state.signature(m))
            self.state.primed = True
            return []

        replies = []
        for msg in messages:
            if not self.state.is_new(msg):
                continue
            kind, payload = parse_query(msg.text)
            if kind == "empty":
                continue
            if kind == "ping":
                reply = "pong"
            elif kind == "help":
                reply = HELP_TEXT
            elif kind == "unknown":
                reply = "未知指令 %s，发送 /help 查看用法" % payload
            else:
                logger.info("收到查书请求: %r", payload)
                result = self.pipeline.run(payload)
                if result.success:
                    reply = "✅ 已推送至 Kindle：%s（来源 %s）" % (
                        result.book.title, result.book.source)
                else:
                    reply = "❌ %s 阶段失败：%s" % (
                        result.stage, result.error or result.message)
            self._reply(reply)
            replies.append(reply)
        return replies

    def run_forever(self, interval: float = 5.0, once: bool = False) -> None:
        logger.info("启动监听 %r，轮询间隔 %ss",
                    self.client.target_chat, interval)
        running = {"on": True, "chat_ready": False}

        def _stop(signum, frame):
            running["on"] = False
            logger.info("收到信号 %s，准备退出", signum)

        signal.signal(signal.SIGINT, _stop)
        try:
            signal.signal(signal.SIGTERM, _stop)
        except (AttributeError, ValueError):
            pass

        while running["on"]:
            try:
                # 自愈：未运行自动拉起、托盘自动恢复；登出则抛 WxLoggedOut
                if hasattr(self.client, "ensure_client"):
                    self.client.ensure_client()
                if not running["chat_ready"]:
                    # 未登录/窗口收托盘时在此等待恢复，不让进程崩掉
                    self.client.open_chat(self.client.target_chat)
                    running["chat_ready"] = True
                    logger.info("会话已打开，进入监听")
                messages = self.client.read_messages()
                replies = self.handle_messages(messages)
                for r in replies:
                    logger.info("回复: %r", r[:80])
            except WxLoggedOut as exc:
                # 唯一需要人工的分支：扫码登录；进程存活、周期性重试
                running["chat_ready"] = False
                logger.warning("等待微信扫码登录（%ss 后重试）: %s", interval, exc)
            except WxUiaError as exc:
                running["chat_ready"] = False
                logger.warning("UIA 异常（%ss 后重试）: %r", interval, exc)
            except Exception:
                logger.exception("轮询未预期异常，继续下一轮")
            if once:
                break
            for _ in range(int(interval * 2)):
                if not running["on"]:
                    break
                time.sleep(0.5)
        logger.info("已停止")


def build_bot() -> WeChatKindleBot:
    """生产装配：真实 uiautomation + 真实流水线（EPUB 直推）。"""
    import uiautomation as uia
    uia.SetGlobalSearchTimeout(8)
    config = load_config()
    pipeline = BookPipeline(config, convert_book=False)
    client = WeChatClient(
        uia,
        target_chat=os.environ.get("WX_TARGET_CHAT", "文件传输助手"))
    return WeChatKindleBot(client, pipeline)


def _normalize_text(text: str) -> str:
    """归一化用于 OCR 容错比较：小写、只留字母数字。"""
    return "".join(ch.lower() for ch in text if ch.isalnum())


def selftest(bot: "WeChatKindleBot") -> int:
    """登录后一键自检：打开目标会话 → 发自检消息 → 回读，不触发查书流水线。

    探针用拉丁字符（OCR 对小字号中文识别不稳），回读做归一化子串匹配。
    """
    bot.client.open_chat(bot.client.target_chat)
    probe = "wkk-selftest %s" % time.strftime("%H%M%S")
    bot.client.send_text(probe)
    time.sleep(2.0)
    messages = bot.client.read_messages()
    print("最近可见消息 %d 条：" % len(messages))
    for m in messages[-8:]:
        print("  [%s] %s | %s" % (
            "右" if m.is_self_side else "左", m.class_name, m.text[:50]))
    needle = _normalize_text(probe)
    hit = any(needle in _normalize_text(m.text) for m in messages)
    print("自检消息回读: %s" % ("OK" if hit else "未读到（检查消息区是否被遮挡，跑 --probe 校准）"))
    return 0 if hit else 2


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout),
                  logging.FileHandler("app.log", encoding="utf-8")])
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             ".env"))
    argv = argv if argv is not None else sys.argv[1:]
    bot = build_bot()

    if "--probe" in argv:
        print(bot.client.dump_tree())
        return 0
    if "--selftest" in argv:
        return selftest(bot)
    interval = float(os.environ.get("WX_POLL_INTERVAL", "5"))
    bot.run_forever(interval=interval, once=("--once" in argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
