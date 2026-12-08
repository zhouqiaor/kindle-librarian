# -*- coding: utf-8 -*-
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from convert import ConvertError
from pipeline import BookPipeline
from search import Book, SearchError
from send import SendError


def make_config():
    return Config(
        smtp_host="smtp.126.com", smtp_port=465,
        smtp_user="sender@example.com", smtp_password="fake",
        kindle_address="yourname@kindle.com",
        ebook_convert=r"C:\fake\ebook-convert.exe",
    )


def good_book():
    return Book("Pride", "Austen", "gutenberg",
                "https://gutenberg.org/1342.epub", {"id": 1342})


class TestPipelineMock(unittest.TestCase):

    def setUp(self):
        self.workdir = os.path.join(
            os.path.dirname(__file__), "_tmp_pipeline")
        os.makedirs(self.workdir, exist_ok=True)
        self.calls = []

        def fake_searcher(query, session=None, timeout=10):
            self.calls.append(("search", query))
            return [good_book()]

        def fake_fetcher(url, dest):
            self.calls.append(("fetch", url))
            with open(dest, "wb") as f:
                f.write(b"EPUB")
            return dest

        def fake_converter(epub, mobi, binary=""):
            self.calls.append(("convert", epub, mobi, binary))
            with open(mobi, "wb") as f:
                f.write(b"MOBI")
            return mobi

        def fake_sender(cfg, book_path, title):
            self.calls.append(("send", title, book_path))
            return {"to": cfg.kindle_address, "subject": title}

        self.deps = dict(searcher=fake_searcher, fetcher=fake_fetcher,
                         converter=fake_converter, sender=fake_sender,
                         resolver=lambda book: book.download_url)

    def tearDown(self):
        for f in os.listdir(self.workdir):
            os.remove(os.path.join(self.workdir, f))
        os.rmdir(self.workdir)

    def _pipeline(self, **overrides):
        deps = dict(self.deps)
        deps.update(overrides)
        return BookPipeline(make_config(), workdir=self.workdir, **deps)

    def test_default_epub_direct_three_stages_no_convert(self):
        """默认 EPUB 直推：search→fetch→send，转换器不得被调用"""
        result = self._pipeline().run("pride")
        self.assertTrue(result.success)
        self.assertEqual(result.stage, "done")
        stages = [c[0] for c in self.calls]
        self.assertEqual(stages, ["search", "fetch", "send"])
        self.assertTrue(result.book_path.endswith(".epub"))
        self.assertEqual(os.path.getsize(result.book_path), 4)

    def test_convert_switch_enables_four_stage_mobi_path(self):
        pipe = self._pipeline(convert_book=True)
        result = pipe.run("pride")
        self.assertTrue(result.success)
        stages = [c[0] for c in self.calls]
        self.assertEqual(stages, ["search", "fetch", "convert", "send"])
        self.assertTrue(result.book_path.endswith(".mobi"))

    def test_empty_search_result(self):
        result = self._pipeline(searcher=lambda query, **k: []).run("xxx")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "search")
        self.assertEqual(result.error, "empty_result")

    def test_metadata_only_no_download_url(self):
        ol_book = Book("Meta", "X", "open_library", None)
        result = self._pipeline(
            searcher=lambda query, **k: [ol_book]).run("meta")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "search")
        self.assertEqual(result.error, "no_download_url")

    def test_search_exception_caught(self):
        def boom(query, **k):
            raise SearchError("network down")
        result = self._pipeline(searcher=boom).run("pride")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "search")

    def test_download_failure_aborts_before_send(self):
        def bad_fetcher(url, dest):
            raise SearchError("404")
        result = self._pipeline(fetcher=bad_fetcher).run("pride")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "download")
        self.assertNotIn("send", [c[0] for c in self.calls])

    def test_convert_failure_aborts_before_send(self):
        def bad_converter(epub, mobi, binary=""):
            raise ConvertError("rc=1")
        result = self._pipeline(
            converter=bad_converter, convert_book=True).run("pride")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "convert")
        self.assertNotIn("send", [c[0] for c in self.calls])

    def test_send_failure_keeps_book_path_for_retry(self):
        def bad_sender(cfg, book_path, title):
            raise SendError("535 auth")
        result = self._pipeline(sender=bad_sender).run("pride")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "send")
        self.assertIsNotNone(result.book_path)
        self.assertTrue(os.path.exists(result.book_path))

    def test_unsafe_title_sanitized_in_filename(self):
        weird = Book("A/B:C*D?", "X", "gutenberg", "https://x/a.epub")
        result = self._pipeline(
            searcher=lambda query, **k: [weird]).run("weird")
        self.assertTrue(result.success)
        # 文件名里不应残留路径分隔符
        self.assertNotIn("/", os.path.basename(result.book_path))

    def test_symbol_only_title_falls_back_to_book_id(self):
        symbol = Book("???", "X", "gutenberg", "https://x/a.epub",
                      meta={"id": 2701})
        result = self._pipeline(
            searcher=lambda query, **k: [symbol]).run("symbols")
        self.assertTrue(result.success)
        self.assertEqual(os.path.basename(result.book_path),
                         "book-2701.epub")

    def test_symbol_only_title_without_id_uses_unknown_fallback(self):
        symbol = Book("***", "X", "gutenberg", "https://x/a.epub")
        result = self._pipeline(
            searcher=lambda query, **k: [symbol]).run("symbols")
        self.assertTrue(result.success)
        self.assertEqual(os.path.basename(result.book_path),
                         "book-unknown.epub")

    def test_resolver_url_is_what_fetcher_receives(self):
        seen = []

        def resolving_fetcher(url, dest):
            seen.append(url)
            with open(dest, "wb") as f:
                f.write(b"EPUB")
            return dest

        pipe = self._pipeline(
            fetcher=resolving_fetcher,
            resolver=lambda book: "https://x/resolved-1661.epub.noimages")
        pipe.run("pride")
        self.assertEqual(seen, ["https://x/resolved-1661.epub.noimages"])

    def test_resolver_failure_falls_back_to_book_url(self):
        seen = []

        def resolving_fetcher(url, dest):
            seen.append(url)
            with open(dest, "wb") as f:
                f.write(b"EPUB")
            return dest

        def broken_resolver(book):
            raise RuntimeError("opds unreachable")

        pipe = self._pipeline(
            fetcher=resolving_fetcher, resolver=broken_resolver)
        result = pipe.run("pride")
        self.assertTrue(result.success)
        self.assertEqual(seen, [good_book().download_url])


class TestPipelineWorkdirLifecycle(unittest.TestCase):
    """P2：自建临时目录的清理语义（注入的 workdir 归调用方，绝不能删）。"""

    def _deps(self):
        def fake_searcher(query, session=None, timeout=10):
            return [good_book()]

        def fake_fetcher(url, dest):
            with open(dest, "wb") as f:
                f.write(b"EPUB")
            return dest

        def fake_sender(cfg, book_path, title):
            return {"to": cfg.kindle_address, "subject": title}

        return dict(searcher=fake_searcher, fetcher=fake_fetcher,
                    sender=fake_sender,
                    resolver=lambda book: book.download_url)

    def test_self_owned_workdir_removed_on_success(self):
        pipe = BookPipeline(make_config(), **self._deps())
        workdir = pipe.workdir
        self.assertTrue(os.path.isdir(workdir))
        result = pipe.run("pride")
        self.assertTrue(result.success)
        self.assertFalse(os.path.exists(workdir))

    def test_self_owned_workdir_kept_on_send_failure(self):
        def bad_sender(cfg, book_path, title):
            raise SendError("535 auth")

        deps = self._deps()
        deps["sender"] = bad_sender
        pipe = BookPipeline(make_config(), **deps)
        workdir = pipe.workdir
        result = pipe.run("pride")
        self.assertFalse(result.success)
        self.assertEqual(result.stage, "send")
        # send 失败保留附件供重试
        self.assertTrue(os.path.exists(result.book_path))
        self.assertTrue(os.path.isdir(workdir))

    def test_injected_workdir_is_never_removed(self):
        injected = os.path.join(os.path.dirname(__file__), "_tmp_injected_wd")
        os.makedirs(injected, exist_ok=True)
        marker = os.path.join(injected, "keep.me")
        with open(marker, "wb") as f:
            f.write(b"x")
        try:
            pipe = BookPipeline(make_config(), workdir=injected,
                                **self._deps())
            result = pipe.run("pride")
            self.assertTrue(result.success)
            self.assertTrue(os.path.isdir(injected))
            self.assertTrue(os.path.exists(marker))  # 调用方目录原样保留
        finally:
            for f in os.listdir(injected):
                os.remove(os.path.join(injected, f))
            os.rmdir(injected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
