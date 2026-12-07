# -*- coding: utf-8 -*-
"""准端到端集成测试（RUN_INTEGRATION=1 开启）：

真实 Gutenberg/Open Library 网络 -> 真实 EPUB 下载 -> 默认 EPUB 直推链路，
仅最后 sender 用 fake（不发真邮件）。SMTP 真实投递已由人工验证过，
此处不重复外发；Calibre 转换为可选能力，由 test_convert.py 单独覆盖。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from pipeline import BookPipeline
from search import fetch_book, search_books


@unittest.skipUnless(os.environ.get("RUN_INTEGRATION") == "1",
                     "联网集成测试，默认跳过；设 RUN_INTEGRATION=1")
class TestPipelineIntegration(unittest.TestCase):

    def setUp(self):
        self.workdir = os.path.join(
            os.path.dirname(__file__), "_tmp_pipeline_integration")
        os.makedirs(self.workdir, exist_ok=True)
        self.sent = []

        def fake_sender(cfg, book_path, title):
            self.sent.append((title, book_path))

        self.config = Config(
            smtp_host="smtp.126.com", smtp_port=465,
            smtp_user="tester@126.com", smtp_password="fake-auth-code",
            kindle_address="yourname@kindle.com",
            ebook_convert="", search_timeout=20)
        self.pipe = BookPipeline(
            self.config,
            searcher=search_books,      # 真实双源聚合（OL 抖动会被容错）
            fetcher=fetch_book,         # 真实 HTTP 下载
            sender=fake_sender,         # 仅推送环节 mock
            workdir=self.workdir,
            convert_book=False)         # 默认 EPUB 直推

    def tearDown(self):
        if os.path.exists(self.workdir):
            for f in os.listdir(self.workdir):
                os.remove(os.path.join(self.workdir, f))
            os.rmdir(self.workdir)

    def test_real_search_download_epub_direct_chain(self):
        result = self.pipe.run("sherlock holmes")
        self.assertTrue(result.success, msg=result.message)
        self.assertEqual(result.stage, "done")
        self.assertEqual(result.book.source, "gutenberg")
        self.assertTrue(result.book_path.endswith(".epub"))
        self.assertTrue(os.path.exists(result.book_path))
        # EPUB 魔数：zip 头 PK
        with open(result.book_path, "rb") as f:
            self.assertEqual(f.read(2), b"PK")
        self.assertGreater(os.path.getsize(result.book_path), 10000)
        # sender 被调用一次且拿到的就是下载的 epub
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][1], result.book_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
