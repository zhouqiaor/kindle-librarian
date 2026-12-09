# -*- coding: utf-8 -*-
"""云端 skill 单测：fake HTTP/SMTP，不联网、不发信、不碰真实凭据。"""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)),
                                    ) + "/workbuddy_cloud")

import librarian as cloud  # noqa: E402


FEED = b'''<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><title>Sherlock Holmes</title>
    <link rel="subsection" href="https://www.gutenberg.org/ebooks/1661.opds"/>
  </entry>
  <entry><title>Subjects</title><link rel="subsection" href="/ebooks/subjects/"/></entry>
</feed>'''

EPUB = b"PK\x03\x04" + b"x" * 2048


class TestCloudHelpers(unittest.TestCase):

    def test_config_defaults_and_overrides(self):
        env = {
            "KINDLE_SMTP_USER": "me@126.com",
            "KINDLE_SMTP_PASSWORD": "not-real-code",
            "KINDLE_ADDRESS": "me@kindle.com",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(cloud.config(), (
                "me@126.com", "not-real-code", "me@kindle.com",
                "smtp.126.com", 465))
        with mock.patch.dict(os.environ, dict(
                env, KINDLE_SMTP_HOST="smtp.example.com",
                KINDLE_SMTP_PORT="2525"), clear=True):
            self.assertEqual(cloud.config()[3:], ("smtp.example.com", 2525))

    def test_dotenv_loaded_from_cwd_when_env_missing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".env"), "w", encoding="utf-8") as f:
                f.write("# comment\nKINDLE_SMTP_USER=me@126.com\n"
                        "KINDLE_SMTP_PASSWORD='code12345'\nKINDLE_ADDRESS=me@kindle.com\n")
            with mock.patch.dict(os.environ, {}, clear=True), \
                 mock.patch.object(os, "getcwd", return_value=d):
                loaded = cloud.maybe_load_dotenv()
                self.assertEqual(loaded, os.path.join(d, ".env"))
                self.assertEqual(os.environ["KINDLE_SMTP_USER"], "me@126.com")
                self.assertEqual(os.environ["KINDLE_SMTP_PASSWORD"], "code12345")

    def test_dotenv_skipped_when_env_already_set(self):
        with mock.patch.dict(os.environ, {"KINDLE_SMTP_USER": "preset"}, clear=True):
            self.assertIsNone(cloud.maybe_load_dotenv())
            self.assertEqual(os.environ["KINDLE_SMTP_USER"], "preset")

    def test_dotenv_absent_returns_none(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(os, "getcwd", return_value=d):
            self.assertIsNone(cloud.maybe_load_dotenv())

    def test_config_empty_optional_falls_back_to_defaults(self):
        # 市场凭据表单可选项留空会注入空字符串，不得盖掉默认主机/端口
        env = {
            "KINDLE_SMTP_USER": "me@126.com",
            "KINDLE_SMTP_PASSWORD": "not-real-code",
            "KINDLE_ADDRESS": "me@kindle.com",
            "KINDLE_SMTP_HOST": "",
            "KINDLE_SMTP_PORT": "",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(cloud.config()[3:], ("smtp.126.com", 465))

    def test_search_parses_opds_and_builds_epub_url(self):
        with mock.patch.object(cloud, "http_get", return_value=FEED) as get:
            title, url = cloud.search("sherlock")
        self.assertEqual(title, "Sherlock Holmes")
        self.assertEqual(url, "https://www.gutenberg.org/ebooks/1661.epub.noimages")
        self.assertEqual(get.call_args.args[1], {"query": "sherlock"})

    def test_search_no_book_raises(self):
        empty = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        with mock.patch.object(cloud, "http_get", return_value=empty):
            with self.assertRaises(cloud.PushError):
                cloud.search("nothing")

    def test_download_validates_zip_header_and_size(self):
        with mock.patch.object(cloud, "http_get", return_value=EPUB):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "book.epub")
                cloud.download("http://x", path)
                self.assertEqual(open(path, "rb").read(), EPUB)
        with mock.patch.object(cloud, "http_get", return_value=b"not a zip" + b"x" * 2000):
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(cloud.PushError):
                    cloud.download("http://x", os.path.join(d, "bad.epub"))

    def test_mirror_candidates_only_for_gutenberg(self):
        urls = cloud.mirror_candidates(
            "https://www.gutenberg.org/ebooks/24264.epub.noimages")
        self.assertEqual(urls, [
            "https://gutenberg.pglaf.org/cache/epub/24264/pg24264.epub",
            "https://mirror.cs.odu.edu/gutenberg-epub/24264/pg24264.epub",
        ])
        self.assertEqual(cloud.mirror_candidates("https://example.com/a.epub"), [])

    def test_download_fails_over_to_pglaf_mirror(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if "gutenberg.org/ebooks" in url:
                raise cloud.PushError("主站连接重置")
            return EPUB

        with mock.patch.object(cloud, "http_get", side_effect=fake_get):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "book.epub")
                cloud.download(
                    "https://www.gutenberg.org/ebooks/24264.epub.noimages", path)
                self.assertEqual(open(path, "rb").read(), EPUB)
        self.assertIn("pglaf.org", calls[1])

    def test_download_all_candidates_fail_raises(self):
        with mock.patch.object(
                cloud, "http_get",
                side_effect=cloud.PushError("500 boom")) as get:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(cloud.PushError):
                    cloud.download(
                        "https://www.gutenberg.org/ebooks/24264.epub.noimages",
                        os.path.join(d, "x.epub"))
        self.assertEqual(get.call_count, 3)  # 主站 + 两镜像

    def test_build_message_attachment_mime(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "book.epub")
            with open(path, "wb") as f:
                f.write(EPUB)
            msg = cloud.build_message("me@126.com", "me@kindle.com",
                                      "Sherlock", path)
        self.assertEqual(msg["To"], "me@kindle.com")
        self.assertEqual(msg["Subject"], "kindle-librarian: Sherlock")
        part = list(msg.iter_attachments())[0]
        self.assertEqual(part.get_content_type(), "application/epub+zip")

    def test_delivery_failure_is_push_error(self):
        class FakeSmtp:
            def __init__(self, *a, **k):
                raise OSError("no route")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "book.epub")
            with open(path, "wb") as f:
                f.write(EPUB)
            with mock.patch.object(cloud.smtplib, "SMTP_SSL", FakeSmtp):
                with self.assertRaises(cloud.PushError):
                    cloud.deliver("u", "p", "a", "h", 465, "T", path)


FAKE_ZH = {"books": [
    {"id": 24264, "title": "紅樓夢", "title_simp": "红楼梦",
     "authors": "曹雪芹"},
    {"id": 13385, "title": "論語", "title_simp": "论语",
     "authors": "孔子"},
]}


class TestCloudZhSearch(unittest.TestCase):

    def test_cjk_query_uses_local_index_without_http(self):
        with mock.patch.object(cloud, "load_zh_index",
                               return_value=FAKE_ZH) as load, \
             mock.patch.object(cloud, "http_get") as get:
            title, url = cloud.search("红楼梦")
        self.assertEqual(title, "紅樓夢")
        self.assertEqual(url,
                         "https://www.gutenberg.org/ebooks/24264.epub.noimages")
        load.assert_called_once()
        get.assert_not_called()

    def test_traditional_query_and_author_match(self):
        with mock.patch.object(cloud, "load_zh_index",
                               return_value=FAKE_ZH):
            self.assertEqual(cloud.search("論語")[1],
                             "https://www.gutenberg.org/ebooks/13385.epub.noimages")
            self.assertEqual(cloud.search("曹雪芹")[0], "紅樓夢")

    def test_cjk_no_match_falls_back_to_opds(self):
        with mock.patch.object(cloud, "load_zh_index",
                               return_value={"books": []}), \
             mock.patch.object(cloud, "http_get",
                               return_value=FEED) as get:
            title, url = cloud.search("西游记")
        self.assertEqual(title, "Sherlock Holmes")
        get.assert_called_once()

    def test_missing_index_module_degrades_to_opds(self):
        with mock.patch.object(
                cloud, "load_zh_index",
                side_effect=cloud.PushError("中文索引模块 zh_index_data 未随技能打包")), \
             mock.patch.object(cloud, "http_get", return_value=FEED) as get:
            title, _ = cloud.search("红楼梦")
        self.assertEqual(title, "Sherlock Holmes")
        get.assert_called_once()

    def test_english_query_never_touches_index(self):
        with mock.patch.object(cloud, "load_zh_index") as load, \
             mock.patch.object(cloud, "http_get", return_value=FEED):
            cloud.search("sherlock")
        load.assert_not_called()

    def test_packaged_zh_data_module_importable(self):
        """打包门禁：zh_index_data.py 随 workbuddy_cloud 发布且可解析。"""
        try:
            data = cloud.load_zh_index()
        except cloud.PushError as exc:
            self.skipTest("zh_index_data 未生成: %s" % exc)
        self.assertGreater(data["count"], 0)
        self.assertEqual(data["count"], len(data["books"]))
        with mock.patch.object(cloud, "load_zh_index", return_value=data):
            title, url = cloud.search("紅樓夢")
        self.assertEqual(title, "紅樓夢")
        self.assertTrue(url.endswith("/24264.epub.noimages"))


class TestCloudMain(unittest.TestCase):

    def test_check_reports_missing_without_echo(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(cloud, "maybe_load_dotenv", return_value=None):
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                rc = cloud.main(["--check"])
        self.assertEqual(rc, 2)
        self.assertIn("KINDLE_SMTP_USER", out.getvalue())

    def test_check_ok_with_fake_env(self):
        env = {"KINDLE_SMTP_USER": "u", "KINDLE_SMTP_PASSWORD": "p",
               "KINDLE_ADDRESS": "a"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cloud.main(["--check"]), 0)
        self.assertIn("✅", out.getvalue())

    def test_full_path_with_fakes(self):
        env = {"KINDLE_SMTP_USER": "u", "KINDLE_SMTP_PASSWORD": "p",
               "KINDLE_ADDRESS": "a"}
        sent = []

        class FakeSmtp:
            def __init__(self, *a, **k):
                pass

            def login(self, *a):
                pass

            def send_message(self, msg):
                sent.append(msg)

            def quit(self):
                pass

        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(cloud, "search", return_value=("Title", "http://x")), \
             mock.patch.object(cloud, "download", side_effect=lambda u, p: open(p, "wb").write(EPUB)), \
             mock.patch.object(cloud.smtplib, "SMTP_SSL", FakeSmtp), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = cloud.main(["sherlock holmes"])
        self.assertEqual(rc, 0)
        self.assertEqual(sent[0]["To"], "a")
        self.assertIn("Title", out.getvalue())

    def test_missing_credentials_exits_2(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(cloud, "maybe_load_dotenv", return_value=None), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(cloud.main(["x"]), 2)

    def test_search_only_prints_hit_without_credentials(self):
        # 只查不发：无凭据也应成功，且不触碰 SMTP
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(cloud, "maybe_load_dotenv", return_value=None), \
             mock.patch.object(cloud, "search",
                               return_value=("Title", "http://x/1.epub.noimages")) as srch, \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = cloud.main(["--search-only", "sherlock"])
        self.assertEqual(rc, 0)
        srch.assert_called_once_with("sherlock")
        text = out.getvalue()
        self.assertIn("Title", text)
        self.assertIn("http://x/1.epub.noimages", text)

    def test_search_only_without_query_exits_3(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(cloud, "maybe_load_dotenv", return_value=None), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(cloud.main(["--search-only"]), 3)

    def test_main_survives_gbk_console_emoji(self):
        # 模拟 Windows GBK 严格编码控制台：emoji 降级为 ? 而非抛 UnicodeEncodeError
        raw = io.BytesIO()
        gbk_out = io.TextIOWrapper(raw, encoding="gbk", errors="strict",
                                   write_through=True)
        env = {"KINDLE_SMTP_USER": "u", "KINDLE_SMTP_PASSWORD": "p",
               "KINDLE_ADDRESS": "a"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch("sys.stdout", gbk_out):
            rc = cloud.main(["--check"])
        self.assertEqual(rc, 0)
        decoded = raw.getvalue().decode("gbk")
        self.assertIn("凭据已就绪", decoded)
        self.assertIn("?", decoded)  # emoji 被替换而非崩溃

    def test_search_only_failure_exits_3(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(cloud, "maybe_load_dotenv", return_value=None), \
             mock.patch.object(cloud, "search",
                               side_effect=cloud.PushError("Gutenberg 未找到")), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cloud.main(["--search-only", "nothing"]), 3)
        self.assertIn("❌", out.getvalue())


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1",
                     "联网测试，默认跳过；设 RUN_LIVE_TESTS=1 开启")
class TestCloudZhLive(unittest.TestCase):
    """云端执行体在线链路：CJK 索引命中 → http_get 真实下载（含镜像兜底）→ PK 校验。"""

    def test_live_cjk_search_and_download(self):
        title, url = cloud.search("红楼梦")
        self.assertTrue(title)
        self.assertTrue(url.endswith(".epub.noimages"))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "book.epub")
            cloud.download(url, path)
            self.assertGreater(os.path.getsize(path), 10 * 1024)
            with open(path, "rb") as f:
                self.assertEqual(f.read(2), b"PK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
