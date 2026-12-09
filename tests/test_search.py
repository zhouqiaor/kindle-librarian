# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
from search import (SearchError, fetch_book, first_downloadable,
                    mirror_candidates, resolve_epub_url, search_books,
                    search_gutenberg, search_gutenberg_zh,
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


FAKE_ZH_INDEX = {
    "version": 1,
    "count": 3,
    "books": [
        {"id": 24264, "title": "紅樓夢", "title_simp": "红楼梦",
         "authors": "曹雪芹"},
        {"id": 13385, "title": "論語", "title_simp": "论语",
         "authors": "孔子"},
        {"id": 20000, "title": "魯迅短篇集", "title_simp": "鲁迅短篇集",
         "authors": "魯迅"},
    ],
}


class TestGutenbergZh(unittest.TestCase):
    """中文本地索引检索：纯离线，索引数据可注入。"""

    def test_simplified_query_matches_simp_alias(self):
        books = search_gutenberg_zh("红楼梦", index=FAKE_ZH_INDEX)
        self.assertEqual(len(books), 1)
        book = books[0]
        self.assertEqual(book.source, "gutenberg_zh")
        self.assertEqual(book.title, "紅樓夢")  # 展示仍用繁体原名
        self.assertEqual(book.author, "曹雪芹")
        self.assertEqual(book.meta["language"], "zh")
        self.assertEqual(book.meta["id"], 24264)
        self.assertEqual(book.download_url,
                         "https://www.gutenberg.org/ebooks/24264.epub.noimages")
        self.assertEqual(book.meta["opds_url"],
                         "https://www.gutenberg.org/ebooks/24264.opds")

    def test_traditional_query_matches_original_title(self):
        books = search_gutenberg_zh("論語", index=FAKE_ZH_INDEX)
        self.assertEqual([b.meta["id"] for b in books], [13385])

    def test_author_match_returns_book(self):
        books = search_gutenberg_zh("曹雪芹", index=FAKE_ZH_INDEX)
        self.assertEqual(books[0].meta["id"], 24264)

    def test_title_hit_ranks_before_author_only_hit(self):
        # 「魯迅」既是 #20000 标题也是作者；另造一本作者含魯迅但标题不含的记录
        index = json.loads(json.dumps(FAKE_ZH_INDEX))
        index["books"].append(
            {"id": 20001, "title": "雜文合集", "title_simp": "杂文合集",
             "authors": "魯迅"})
        books = search_gutenberg_zh("魯迅", index=index)
        self.assertEqual(books[0].meta["id"], 20000)  # 标题命中优先
        self.assertEqual(books[-1].meta["id"], 20001)

    def test_no_match_returns_empty_list(self):
        self.assertEqual(search_gutenberg_zh("西游记", index=FAKE_ZH_INDEX), [])

    def test_limit_enforced(self):
        index = json.loads(json.dumps(FAKE_ZH_INDEX))
        index["books"].append(
            {"id": 20002, "title": "魯迅書信", "title_simp": "鲁迅书信",
             "authors": "魯迅"})
        books = search_gutenberg_zh("魯", limit=1, index=index)
        self.assertEqual(len(books), 1)

    def test_missing_index_file_raises_search_error(self):
        with self.assertRaises(SearchError):
            search_gutenberg_zh("红楼梦",
                                index_path=os.path.join(os.path.dirname(__file__),
                                                        "_no_such_zh.json"))

    def test_packaged_index_present_and_well_formed(self):
        """打包门禁：随仓索引存在、计数自洽、每条记录字段齐全。"""
        path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "gutenberg_zh_index.json")
        if not os.path.exists(path):
            self.skipTest("索引尚未构建：python tools/build_zh_index.py")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertGreater(data["count"], 0)
        self.assertEqual(data["count"], len(data["books"]))
        for rec in data["books"]:
            self.assertIsInstance(rec["id"], int)
            self.assertTrue(rec["title"])
            self.assertIn("authors", rec)


class TestCjkRouting(unittest.TestCase):
    """search_books 的 CJK 自动路由：显式 sources 不受影响。"""

    def _fakes(self, calls):
        def make(name):
            def func(query, limit=5, session=None, timeout=10):
                calls.append(name)
                if name == "gutenberg_zh":
                    return [Book("Z", "A", "gutenberg_zh", "https://z/x.epub")]
                return []
            return func
        return {k: make(k) for k in ("gutenberg_zh", "gutenberg",
                                     "open_library")}

    def test_cjk_query_routes_zh_first(self):
        calls = []
        with mock.patch.dict("search._SOURCE_FUNCS", self._fakes(calls),
                             clear=True):
            books = search_books("红楼梦")
        self.assertEqual(calls[0], "gutenberg_zh")
        self.assertEqual(books[0].source, "gutenberg_zh")

    def test_non_cjk_keeps_default_sources(self):
        calls = []
        with mock.patch.dict("search._SOURCE_FUNCS", self._fakes(calls),
                             clear=True):
            search_books("sherlock holmes")
        self.assertNotIn("gutenberg_zh", calls)
        self.assertEqual(calls, ["gutenberg", "open_library"])

    def test_explicit_sources_never_rewritten(self):
        calls = []
        with mock.patch.dict("search._SOURCE_FUNCS", self._fakes(calls),
                             clear=True):
            search_books("红楼梦", sources=("gutenberg",))
        self.assertEqual(calls, ["gutenberg"])


class TestMirrorFailover(unittest.TestCase):
    PRIMARY = "https://www.gutenberg.org/ebooks/24264.epub.noimages"

    def test_mirror_candidates_for_gutenberg_url(self):
        urls = mirror_candidates(self.PRIMARY)
        self.assertEqual(urls[0],
                         "https://gutenberg.pglaf.org/cache/epub/24264/pg24264.epub")
        # ODU 镜像为扁平书号目录（真机 HEAD 200 验证，非数字分节布局）
        self.assertEqual(
            urls[1],
            "https://mirror.cs.odu.edu/gutenberg-epub/24264/pg24264.epub")

    def test_non_gutenberg_url_has_no_mirrors(self):
        self.assertEqual(mirror_candidates("https://example.com/a.epub"), [])

    def test_fetch_fails_over_to_pglaf_mirror(self):
        class MirrorSession:
            def __init__(self):
                self.tried = []

            def get(self, url, timeout=None, stream=False):
                self.tried.append(url)
                if "gutenberg.org/ebooks" in url:
                    raise requests.ConnectionError("connection reset")
                return FakeResponse()  # 镜像返回合法 EPUB 字节流

        session = MirrorSession()
        dest = os.path.join(os.path.dirname(__file__), "_tmp_mirror.epub")
        if os.path.exists(dest):
            os.remove(dest)
        try:
            path = fetch_book(self.PRIMARY, dest, session=session)
            self.assertTrue(os.path.exists(path))
            self.assertGreater(os.path.getsize(path), 0)
            self.assertIn("pglaf.org", session.tried[1])
        finally:
            if os.path.exists(dest):
                os.remove(dest)

    def test_all_urls_failing_raises_and_removes_partial(self):
        class DeadSession:
            def get(self, url, timeout=None, stream=False):
                raise requests.HTTPError("500 boom")

        dest = os.path.join(os.path.dirname(__file__), "_tmp_dead.epub")
        if os.path.exists(dest):
            os.remove(dest)
        try:
            with self.assertRaises(SearchError):
                fetch_book(self.PRIMARY, dest, session=DeadSession())
            self.assertFalse(os.path.exists(dest))
        finally:
            if os.path.exists(dest):
                os.remove(dest)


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


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1",
                     "联网测试，默认跳过；设 RUN_LIVE_TESTS=1 开启")
class TestGutenbergZhLive(unittest.TestCase):
    """中文源在线链路：本地索引命中 → 主站/镜像真实收购 → zip 头校验。"""

    def test_live_zh_index_hit_downloads_real_epub(self):
        books = search_gutenberg_zh("红楼梦", limit=3)
        self.assertTrue(books)
        book = books[0]
        self.assertEqual(book.source, "gutenberg_zh")
        self.assertEqual(book.meta["language"], "zh")
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "zh.epub")
            # 主站间歇 000 时 fetch_book 内部自动转 pglaf/ODU 镜像
            fetch_book(book.download_url, dest, timeout=30)
            with open(dest, "rb") as f:
                head = f.read(4)
            size = os.path.getsize(dest)
        self.assertEqual(head[:2], b"PK")
        self.assertGreater(size, 10 * 1024)

    def test_live_cjk_routing_orders_zh_first_and_url_live(self):
        books = search_books("論語", limit=5, timeout=20)
        self.assertTrue(books)
        self.assertEqual(books[0].source, "gutenberg_zh")
        resp = requests.get(books[0].download_url, timeout=30, stream=True)
        try:
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.raw.read(4)[:2], b"PK")
        finally:
            resp.close()

    def test_live_mirrors_serve_identical_content_length(self):
        candidates = mirror_candidates(
            "https://www.gutenberg.org/ebooks/24264.epub.noimages")
        self.assertEqual(len(candidates), 2)
        lengths = []
        for url in candidates:
            resp = requests.get(url, timeout=30, stream=True)
            try:
                self.assertEqual(resp.status_code, 200)
                lengths.append(int(resp.headers["Content-Length"]))
            finally:
                resp.close()
        # 两镜像互为字节级佐证；与主站历史核验值同量级（>1MB）
        self.assertEqual(lengths[0], lengths[1])
        self.assertGreater(lengths[0], 1_000_000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
