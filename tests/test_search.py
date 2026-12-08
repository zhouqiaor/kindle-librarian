# -*- coding: utf-8 -*-
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
from search import (SearchError, fetch_book, first_downloadable,
                    resolve_epub_url, search_books, search_gutenberg,
                    search_open_library)
from search import Book, GUTENBERG_BASE


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self._payload = payload
        self.content = content
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload

    def iter_content(self, chunk_size=8192):
        yield b"EPUBBYTES" * 10


class FailingResponse(FakeResponse):
    def raise_for_status(self):
        raise requests.HTTPError("500 boom")


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, params=None, timeout=None, stream=False):
        self.calls.append((url, params, timeout))
        return self.response


# 镜像真实 Gutenberg 搜索 OPDS 的两级目录结构：
# 导航条目（Subjects）+ 书籍条目（只给 /ebooks/{id}.opds 子目录链接，无 author）
OPDS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Subjects</title>
    <link rel="subsection"
          type="application/atom+xml;profile=opds-catalog"
          href="/ebooks/subjects/search.opds/?query=pride"/>
    <link rel="http://opds-spec.org/image/thumbnail"
          type="image/png" href="data:image/png;base64,AAAA"/>
  </entry>
  <entry>
    <title>Pride and Prejudice</title>
    <id>https://www.gutenberg.org/ebooks/1342.opds</id>
    <link rel="subsection"
          type="application/atom+xml;profile=opds-catalog"
          href="/ebooks/1342.opds"/>
    <link rel="http://opds-spec.org/image/thumbnail"
          type="image/png" href="data:image/png;base64,AAAA"/>
  </entry>
</feed>"""

OL_PAYLOAD = {
    "docs": [
        {"title": "Some Book", "author_name": ["Writer X"],
         "key": "/works/OL1", "first_publish_year": 2001}
    ]
}


class TestSearchMock(unittest.TestCase):

    def test_gutenberg_opds_extracts_epub_url(self):
        session = FakeSession(FakeResponse(content=OPDS_SAMPLE))
        books = search_gutenberg("pride", session=session)
        self.assertEqual(len(books), 1)
        book = books[0]
        self.assertEqual(book.source, "gutenberg")
        # 一级 feed 无 author，落 Unknown
        self.assertEqual(book.author, "Unknown")
        self.assertEqual(book.meta["id"], 1342)
        self.assertEqual(book.download_url,
                         "https://www.gutenberg.org/ebooks/1342.epub.noimages")
        self.assertEqual(book.meta["opds_url"],
                         "https://www.gutenberg.org/ebooks/1342.opds")
        self.assertIn("gutenberg.org", session.calls[0][0])

    def test_navigation_entries_without_book_id_are_skipped(self):
        xml = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>Authors</title><id>https://x/authors</id>
            <link rel="subsection" type="application/atom+xml"
                  href="/ebooks/authors/search.opds/?q=x"/>
          </entry>
          <entry><title>Real Book</title>
            <id>https://www.gutenberg.org/ebooks/9.opds</id>
            <link rel="subsection" type="application/atom+xml;profile=opds-catalog"
                  href="/ebooks/9.opds"/>
          </entry></feed>"""
        books = search_gutenberg("x",
                                 session=FakeSession(FakeResponse(content=xml)))
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0].title, "Real Book")
        self.assertEqual(books[0].download_url,
                         "https://www.gutenberg.org/ebooks/9.epub.noimages")
        self.assertEqual(books[0].meta["id"], 9)

    def test_open_library_has_no_direct_url(self):
        session = FakeSession(FakeResponse(payload=OL_PAYLOAD))
        books = search_open_library("some", session=session)
        self.assertEqual(len(books), 1)
        self.assertIsNone(books[0].download_url)
        self.assertEqual(books[0].meta["key"], "/works/OL1")

    def test_aggregate_skips_failing_source(self):
        """按 URL 路由：Gutenberg 正常、Open Library 报 500，
        search_books 应吞掉单源故障，仍返回 Gutenberg 结果。"""
        class RoutingSession:
            def get(self, url, params=None, timeout=None, stream=False):
                if "gutenberg.org" in url:
                    return FakeResponse(content=OPDS_SAMPLE)
                return FailingResponse()

        books = search_books(
            "pride",
            sources=("gutenberg", "open_library"),
            session=RoutingSession())
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0].source, "gutenberg")

    def test_empty_query_rejected(self):
        with self.assertRaises(SearchError):
            search_books("  ")

    def test_first_downloadable(self):
        ol_book = Book("Meta only", "A", "open_library", None)
        gu_book = Book("Real", "B", "gutenberg", "https://x/b.epub")
        self.assertIsNone(first_downloadable([ol_book]))
        self.assertEqual(first_downloadable([ol_book, gu_book]), gu_book)

    def test_fetch_book_writes_nonempty_file(self):
        session = FakeSession(FakeResponse())
        dest = os.path.join(os.path.dirname(__file__), "_tmp_dl.epub")
        try:
            path = fetch_book("https://x/b.epub", dest, session=session)
            self.assertTrue(os.path.exists(path))
            self.assertGreater(os.path.getsize(path), 0)
        finally:
            if os.path.exists(dest):
                os.remove(dest)

    def test_fetch_book_enforces_size_cap_and_removes_partial(self):
        class BigResponse(FakeResponse):
            def iter_content(self, chunk_size=8192):
                for _ in range(4):
                    yield b"x" * 1024  # 共 4096 字节

        session = FakeSession(BigResponse())
        dest = os.path.join(os.path.dirname(__file__), "_tmp_cap.epub")
        if os.path.exists(dest):
            os.remove(dest)
        try:
            with self.assertRaises(SearchError):
                fetch_book("https://x/big.epub", dest, session=session,
                           max_bytes=2048)
            self.assertFalse(os.path.exists(dest))  # 半成品已清理
        finally:
            if os.path.exists(dest):
                os.remove(dest)

    def test_http_error_wrapped_as_search_error(self):
        session = FakeSession(FailingResponse())
        with self.assertRaises(SearchError):
            search_gutenberg("x", session=session)


OPDS_ACQ_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Sherlock Holmes</title>
    <link type="application/x-mobipocket-ebook"
          rel="http://opds-spec.org/acquisition"
          href="https://www.gutenberg.org/ebooks/1661.kindle.noimages"/>
    <link type="application/epub+zip"
          rel="http://opds-spec.org/acquisition"
          title="EPUB3 (images)"
          href="https://www.gutenberg.org/ebooks/1661.epub3.images"/>
    <link type="application/epub+zip"
          rel="http://opds-spec.org/acquisition"
          title="EPUB (no images)"
          href="https://www.gutenberg.org/ebooks/1661.epub.noimages"/>
  </entry>
</feed>"""


class TestResolveEpubUrl(unittest.TestCase):

    def _book(self):
        return Book("Sherlock", "Doyle", "gutenberg",
                    GUTENBERG_BASE + "/ebooks/1661.epub.noimages",
                    {"id": 1661,
                     "opds_url": GUTENBERG_BASE + "/ebooks/1661.opds"})

    def test_prefers_noimages_acquisition_link(self):
        session = FakeSession(FakeResponse(content=OPDS_ACQ_SAMPLE))
        url = resolve_epub_url(self._book(), session=session)
        self.assertEqual(url,
                         "https://www.gutenberg.org/ebooks/1661.epub.noimages")

    def test_relative_href_resolved_against_base(self):
        xml = OPDS_ACQ_SAMPLE.replace(
            b"https://www.gutenberg.org/ebooks/1661.epub.noimages",
            b"/ebooks/1661.epub.noimages")
        session = FakeSession(FakeResponse(content=xml))
        url = resolve_epub_url(self._book(), session=session)
        self.assertEqual(url,
                         GUTENBERG_BASE + "/ebooks/1661.epub.noimages")

    def test_network_failure_falls_back_to_constructed_url(self):
        session = FakeSession(FailingResponse())
        book = self._book()
        self.assertEqual(resolve_epub_url(book, session=session),
                         book.download_url)

    def test_book_without_opds_url_returns_download_url_directly(self):
        book = Book("X", "Y", "gutenberg", "https://x/a.epub")
        self.assertEqual(resolve_epub_url(book, session=FakeSession(None)),
                         "https://x/a.epub")

    def test_no_epub_acquisition_falls_back(self):
        xml = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><link type="application/x-mobipocket-ebook"
    rel="http://opds-spec.org/acquisition"
    href="https://www.gutenberg.org/ebooks/1661.kindle.noimages"/></entry>
</feed>"""
        session = FakeSession(FakeResponse(content=xml))
        book = self._book()
        self.assertEqual(resolve_epub_url(book, session=session),
                         book.download_url)


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1",
                     "联网测试，默认跳过；设 RUN_LIVE_TESTS=1 开启")
class TestSearchLive(unittest.TestCase):

    def test_live_gutenberg_opds_returns_epub(self):
        books = search_gutenberg("sherlock holmes", limit=3, timeout=20)
        self.assertTrue(books)
        self.assertTrue(any(b.download_url for b in books))
        # 构造的直链必须真实可下载（HEAD 200 + epub 类型）
        head = requests.head(books[0].download_url,
                             timeout=20, allow_redirects=True)
        self.assertEqual(head.status_code, 200)
        self.assertIn("epub", head.headers.get("Content-Type", ""))

    def test_live_open_library_returns_metadata(self):
        # 本机到 openlibrary.org 存在间歇性 SSL EOF（网络抖动），
        # live 测试自身做有限重试；持续不可用仍会失败，不掩盖真故障
        import time
        last_exc = None
        for attempt in range(3):
            try:
                books = search_open_library(
                    "sherlock holmes", limit=3, timeout=20)
                break
            except SearchError as exc:
                last_exc = exc
                time.sleep(2)
        else:
            self.fail("Open Library 连续 3 次不可用: %r" % last_exc)
        self.assertTrue(books)
        self.assertEqual(books[0].source, "open_library")


if __name__ == "__main__":
    unittest.main(verbosity=2)
