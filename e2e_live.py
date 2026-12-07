# -*- coding: utf-8 -*-
"""真机端到端驱动：真实 UIA+OCR 收消息 → 真实 Gutenberg 搜书下载 → 真实 SMTP 推 Kindle。

前置：PC 微信已登录、.env 已配置、聊天窗口未被遮挡。
手机不在手边时，本脚本用 UIA 以「本人输入」方式注入一条书名消息
（不经 bot._reply，故不会进防自激 sent 集合），后续处理与生产完全同构。
手机在身边时，也可直接给「文件传输助手」发书名，本脚本只负责轮询验证。

用法：
  python -X utf8 e2e_live.py "sherlock holmes"
  python -X utf8 e2e_live.py            # 不注入，只等手机端真实来消息（120s 超时）
"""
from __future__ import annotations

import logging
import os
import sys
import time

from app import BotState, WeChatKindleBot, build_bot, load_dotenv

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout),
              logging.FileHandler("e2e_live.log", encoding="utf-8")])
logger = logging.getLogger("kindle-librarian.e2e")

TIMEOUT_SECONDS = 150
POLL_SECONDS = 6


def main(argv: list[str]) -> int:
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    injected = argv[1].strip() if len(argv) > 1 else ""
    bot: WeChatKindleBot = build_bot()
    bot.client.open_chat(bot.client.target_chat)

    # 第 1 轮：建立基线，历史消息一律不处理
    baseline = bot.client.read_messages()
    bot.handle_messages(baseline)
    logger.info("基线建立，可见消息 %d 条", len(baseline))

    if injected:
        logger.info("注入查书消息（模拟手机端来消息）: %r", injected)
        bot.client.send_text(injected)
        time.sleep(2.5)

    deadline = time.time() + TIMEOUT_SECONDS
    while time.time() < deadline:
        messages = bot.client.read_messages()
        replies = bot.handle_messages(messages)
        if replies:
            for text in replies:
                logger.info("机器人回复: %s", text)
            ok = any("✅" in t for t in replies)
            print("\nE2E %s" % ("PASS ✅" if ok else "FAIL（回复了但未成功推送）"))
            return 0 if ok else 3
        time.sleep(POLL_SECONDS)

    print("\nE2E TIMEOUT：未观察到机器人回复")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
