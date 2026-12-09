# -*- coding: utf-8 -*-
"""离线索引构建脚本测试：合成 gzip 目录与假 Gutendex 响应，不联网。"""
import gzip
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import build_zh_index as builder  # noqa: E402

HEADER = ("Text#,Type,Issued,Title,Language,Authors,Subjects,LoCC,"
          "Bookshelves\r\n")


def _gzip_csv(rows: str) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write((HEADER + rows).encode("utf-8"))
    return buf.getvalue()


class TestCatalogParse(unittest.TestCase):

    def test_filters_text_zh_rows_only(self):
        raw = _gzip_csv(
            "24264,Text,2008,紅樓夢,zh,曹雪芹,小說,,\r\n"
            "1342,Text,1813,Pride and Prejudice,en,Austen,Fiction,,\r\n"
            "99,Sound,2000,有聲書,zh,某人,,,,\r\n"
            "88,Text,2001,古文觀止,zh; en,吳楚才,散文,,\r\n"
        )
        records = builder.records_from_catalog(raw)
        self.assertEqual([r["id"] for r in records], [24264, 88])
        self.assertEqual(records[0]["title"], "紅樓夢")
        self.assertEqual(records[0]["authors"], "曹雪芹")

    def test_gutendex_pagination_collected(self):
        page1 = {"results": [
            {"id": 13385, "title": "論語",
             "authors": [{"name": "孔子"}], "subjects": ["儒家"]}],
            "next": "https://gutendex.com/books?page=2"}
        page2 = {"results": [
            {"id": 24264, "title": "紅樓夢",
             "authors": [{"name": "曹雪芹"}, {"name": "高鶚"}],
             "subjects": []}], "next": None}
        payloads = [json.dumps(page1).encode("utf-8"),
                    json.dumps(page2).encode("utf-8")]
        with mock.patch.object(builder, "_http_get", side_effect=payloads):
            records = builder.records_from_gutendex()
        self.assertEqual([r["id"] for r in records], [13385, 24264])
        self.assertEqual(records[1]["authors"], "曹雪芹; 高鶚")

    def test_build_books_uses_zhconv_when_available(self):
        with mock.patch.object(builder, "_to_simplified",
                               lambda text, locale: "简体标题"):
            books = builder.build_books(
                [{"id": 1, "title": "繁體標題", "authors": "作者",
                  "subjects": ""}])
        self.assertEqual(books[0]["title"], "繁體標題")
        self.assertEqual(books[0]["title_simp"], "简体标题")

    def test_build_books_without_zhconv_leaves_alias_blank(self):
        with mock.patch.object(builder, "_to_simplified", None):
            books = builder.build_books(
                [{"id": 1, "title": "Title", "authors": "A",
                  "subjects": ""}])
        self.assertEqual(books[0]["title_simp"], "")

    def test_records_with_empty_title_dropped(self):
        with mock.patch.object(builder, "_to_simplified", None):
            books = builder.build_books(
                [{"id": 1, "title": "  ", "authors": "A", "subjects": ""}])
        self.assertEqual(books, [])

    def test_write_outputs_roundtrip_and_cloud_module(self):
        books = [{"id": 24264, "title": "紅樓夢", "title_simp": "红楼梦",
                  "authors": "曹雪芹"}]
        with tempfile.TemporaryDirectory() as d:
            json_path, data_path = builder.write_outputs(books, "catalog", d)
            with open(json_path, encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(payload["count"], 1)
            self.assertEqual(payload["source"], "catalog")
            self.assertEqual(payload["books"][0]["title_simp"], "红楼梦")
            # 云端数据模块可 import 且内含等价 JSON 字符串
            ns = {"__name__": "zh_index_data"}
            with open(data_path, encoding="utf-8") as f:
                exec(compile(f.read(), data_path, "exec"), ns)
            embedded = json.loads(ns["INDEX_JSON"])
            self.assertEqual(embedded["books"], books)


if __name__ == "__main__":
    unittest.main(verbosity=2)
