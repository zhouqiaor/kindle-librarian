# -*- coding: utf-8 -*-
"""邮件入口运行器：IMAP 轮询 -> BookPipeline -> SMTP 回执，全程不碰微信。

把 receiver_email.EmailReceiver（通道）与 pipeline.BookPipeline（查书发书）
编成一个可长期后台运行的循环；通道抖动（ReceiverError）只记日志不退出。
纯逻辑 seam handle_queries 离线可测，run_forever 的所有外部件均可注入 fake。
"""
from __future__ import annotations

import logging
import os
import time

from pipeline import PipelineResult
from receiver_email import EmailQuery, EmailReceiver, ReceiverError

logger = logging.getLogger("kindle-librarian.email-runner")


def result_body(result: PipelineResult) -> str:
    """流水线结果 -> 确认回信正文。"""
    if result.success:
        title = result.book.title if result.book else "(未知书名)"
        return ("✅ 已推送至 Kindle：《%s》\n来源：%s"
                % (title, result.book.source if result.book else "未知来源"))
    return "❌ %s 阶段失败：%s" % (
        result.stage, result.error or result.message)


def handle_queries(receiver: EmailReceiver, pipeline,
                   queries: list[EmailQuery]) -> list:
    """处理一轮邮件指令：逐条跑流水线并回信，返回 (query, result) 列表。"""
    outcomes = []
    for query in queries:
        logger.info("邮件指令: %r <- %s", query.subject, query.from_addr)
        result = pipeline.run(query.subject)
        receiver.reply(query.from_addr, query.subject, result_body(result))
        outcomes.append((query, result))
    return outcomes


def run_forever(config, interval: float = 30.0, once: bool = False,
                receiver=None, pipeline=None, sleeper=time.sleep) -> int:
    """轮询循环。receiver/pipeline/sleeper 均可注入；通道异常不杀进程。

    once=True 跑一轮即退（集成测试/定时任务模式）。
    """
    receiver = receiver or EmailReceiver(config)
    if pipeline is None:
        from pipeline import BookPipeline
        pipeline = BookPipeline(config, convert_book=False)
    while True:
        try:
            queries = receiver.poll()
            handle_queries(receiver, pipeline, queries)
        except ReceiverError as exc:
            logger.warning("邮件通道异常（%ss 后重试）: %r", interval, exc)
        if once:
            return 0
        sleeper(interval)


def main() -> int:
    import sys
    from app import load_dotenv
    from config import load_config
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout),
                  logging.FileHandler("email_runner.log", encoding="utf-8")])
    load_dotenv()
    run_forever(load_config(),
                interval=float(os.environ.get(
                    "KINDLE_IMAP_POLL_INTERVAL", "30")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
