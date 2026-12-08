# -*- coding: utf-8 -*-
"""编排模块：搜索 -> 下载 -> (可选转换) -> 推送 的流水线。

默认 convert_book=False：EPUB 直推 Kindle（亚马逊服务端转换，
MOBI 已退出官方支持清单）。需要本地精修排版时可显式开启 Calibre 转换。
所有外部依赖（searcher/fetcher/converter/sender）均可注入，
单测传入 fake 即可离线验证完整链路与各失败分支。
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from typing import Callable

from convert import ConvertError, convert_to_mobi
from search import (Book, fetch_book, first_downloadable, resolve_epub_url,
                    search_books)
from send import SendError, send_to_kindle

logger = logging.getLogger("wechat-kindle.pipeline")

STAGES = ("search", "download", "convert", "send", "done")


def safe_book_name(book: Book) -> str:
    """标题清洗为安全文件名；纯符号/空白标题清洗后为空时，回退 Gutenberg book id，
    避免退化成 `.epub` 隐藏文件及同名书互相覆盖。"""
    name = "".join(c for c in book.title
                   if c.isalnum() or c in " ._-").strip()[:60]
    if name:
        return name
    book_id = (book.meta or {}).get("id")
    return "book-%s" % book_id if book_id is not None else "book-unknown"


@dataclass
class PipelineResult:
    success: bool
    stage: str                      # 终止时所处阶段
    message: str
    book: Book | None = None
    book_path: str | None = None   # 最终投递的附件路径（epub 或 mobi）
    error: str | None = None


class BookPipeline:
    """默认构造接真实实现；测试可注入任意 fake 依赖。"""

    def __init__(self, config,
                 searcher: Callable = search_books,
                 fetcher: Callable = fetch_book,
                 converter: Callable = convert_to_mobi,
                 sender: Callable = send_to_kindle,
                 resolver: Callable = resolve_epub_url,
                 workdir: str | None = None,
                 convert_book: bool = False):
        self.config = config
        self.searcher = searcher
        self.fetcher = fetcher
        self.converter = converter
        self.sender = sender
        self.resolver = resolver
        self.convert_book = convert_book
        # 仅清理流水线自建的临时目录；外部注入的 workdir 归调用方管理
        self._owns_workdir = workdir is None
        self.workdir = workdir or tempfile.mkdtemp(prefix="wkk_")

    def _cleanup_workdir(self) -> None:
        if self._owns_workdir and os.path.isdir(self.workdir):
            shutil.rmtree(self.workdir, ignore_errors=True)

    def run(self, query: str) -> PipelineResult:
        logger.info("pipeline start query=%r convert=%s",
                    query, self.convert_book)

        # 1. 搜索
        try:
            books = self.searcher(
                query, session=None,
                timeout=getattr(self.config, "search_timeout", 10))
        except Exception as exc:  # 搜索器自身抛错
            self._cleanup_workdir()
            return self._fail("search", "搜索异常", exc)
        if not books:
            self._cleanup_workdir()
            return PipelineResult(False, "search", "无搜索结果: %s" % query,
                                  error="empty_result")

        target = first_downloadable(books)
        if target is None:
            self._cleanup_workdir()
            return PipelineResult(
                False, "search",
                "命中 %d 条元数据但无 EPUB 直链（OL 常见），需换 Gutenberg 源"
                % len(books), error="no_download_url")

        # 二级 OPDS 校验真实 acquisition 链接；任何异常回退约定直链（离线/旧行为兼容）
        try:
            download_url = self.resolver(target)
        except Exception as exc:  # 解析器自身故障不得阻断主链路
            logger.warning("epub url resolve failed, fallback: %r", exc)
            download_url = target.download_url

        # 2. 下载
        safe_name = safe_book_name(target)
        epub_path = os.path.join(self.workdir, safe_name + ".epub")
        try:
            self.fetcher(download_url, epub_path)
        except Exception as exc:
            self._cleanup_workdir()
            return self._fail("download", "下载失败", exc, book=target)

        book_path = epub_path
        # 3. 可选转换（默认跳过：EPUB 直推）
        if self.convert_book:
            mobi_path = os.path.join(self.workdir, safe_name + ".mobi")
            try:
                self.converter(epub_path, mobi_path,
                               binary=getattr(self.config, "ebook_convert", ""))
            except ConvertError as exc:
                self._cleanup_workdir()
                return self._fail("convert", "格式转换失败", exc, book=target)
            book_path = mobi_path

        # 4. 推送
        try:
            self.sender(self.config, book_path, target.title)
        except SendError as exc:
            # send 失败保留附件供重试（既有契约），不清理 workdir
            return self._fail("send", "Kindle 推送失败", exc,
                              book=target, book_path=book_path)

        self._cleanup_workdir()
        logger.info("pipeline done title=%r file=%s",
                    target.title, os.path.basename(book_path))
        return PipelineResult(True, "done", "已推送: %s" % target.title,
                              book=target, book_path=book_path)

    @staticmethod
    def _fail(stage: str, message: str, exc,
              book: Book | None = None, book_path: str | None = None):
        logger.warning("pipeline fail at %s: %r", stage, exc)
        return PipelineResult(False, stage, message, book=book,
                              book_path=book_path, error=str(exc))
