# -*- coding: utf-8 -*-
"""离线构建 Project Gutenberg 中文馆藏索引（构建期工具，不进运行时依赖）。

背景（见 docs/research/2026-12-08-chinese-book-sources.md）：
Gutenberg 在线 OPDS/HTML 搜索对 CJK 关键词硬 404、l1 语言参数被静默忽略，
因此中文书的「发现」做成本地索引，「收购」仍走现有 OPDS/直链链路。

两个数据源，任选其一：
  --source catalog  下载 pg_catalog.csv.gz（权威，含作者/主题，约 5.6MB）
  --source gutendex Gutendex ?languages=zh 分页 JSON（备用，网络抖动带重试）

产出两份等价索引（444 本上下，随上游变化）：
  gutenberg_zh_index.json      桌面端 search.py 读取（模块同目录）
  workbuddy_cloud/zh_index_data.py  云端零依赖单文件版（import 常量，免数据文件路径问题）

简繁别名：zhconv 可用时生成 title_simp（简体），不可用则只保留繁体原名并告警；
运行期零依赖，zhconv 仅是构建期可选依赖。

用法：
  python tools/build_zh_index.py --source catalog
  python tools/build_zh_index.py --source gutendex --out-dir .
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

CATALOG_URL = ("https://www.gutenberg.org/cache/epub/feeds/"
               "pg_catalog.csv.gz")
GUTENDEX_URL = "https://gutendex.com/books"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    from zhconv import convert as _to_simplified
except ImportError:  # 构建期可选依赖
    _to_simplified = None


def _http_get(url: str, timeout: int = 60, retries: int = 3) -> bytes:
    last_exc = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read()
        except OSError as exc:  # 本机 Gutendex 间歇 000/503，退避重试
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("下载失败 %s: %r" % (url, last_exc))


def records_from_catalog(raw_gz: bytes) -> list[dict]:
    """pg_catalog.csv.gz：只取 Type=Text 且 Language 含 zh 的行。"""
    text = gzip.decompress(raw_gz).decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    records = []
    for row in reader:
        if row.get("Type") != "Text":
            continue
        langs = (row.get("Language") or "").split(";")
        if not any(l.strip().startswith("zh") for l in langs):
            continue
        records.append({
            "id": int(row["Text#"]),
            "title": (row.get("Title") or "").strip(),
            "authors": (row.get("Authors") or "").strip(),
            "subjects": (row.get("Subjects") or "").strip(),
        })
    return records


def records_from_gutendex() -> list[dict]:
    """Gutendex 分页拉取 languages=zh 全集（仅书籍，无作者页噪声）。"""
    records: list[dict] = []
    url = GUTENDEX_URL + "?languages=zh"
    while url:
        data = json.loads(_http_get(url).decode("utf-8"))
        for item in data.get("results", []):
            persons = item.get("authors") or []
            records.append({
                "id": int(item["id"]),
                "title": (item.get("title") or "").strip(),
                "authors": "; ".join(p.get("name", "") for p in persons),
                "subjects": "; ".join(item.get("subjects") or [])[:500],
            })
        url = data.get("next")
    return records


def build_books(records: list[dict]) -> list[dict]:
    missing_simp = 0
    books = []
    for rec in sorted(records, key=lambda r: r["id"]):
        title = (rec["title"] or "").strip()
        if not title:
            continue
        book = {
            "id": rec["id"],
            "title": title,
            "title_simp": _to_simplified(title, "zh-cn") if _to_simplified else "",
            "authors": rec.get("authors", "") or "Unknown",
        }
        if not book["title_simp"]:
            missing_simp += 1
        books.append(book)
    if _to_simplified is None:
        print("WARNING: zhconv 未安装，title_simp 留空；"
              "pip install zhconv 后重跑以生成简体别名", file=sys.stderr)
    elif missing_simp:
        print("WARNING: %d 条无简体别名（原样为简体或空）" % missing_simp,
              file=sys.stderr)
    return books


def write_outputs(books: list[dict], source: str, out_dir: str) -> tuple[str, str]:
    payload = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source,
        "count": len(books),
        "books": books,
    }
    json_path = os.path.join(out_dir, "gutenberg_zh_index.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    cloud_dir = os.path.join(out_dir, "workbuddy_cloud")
    os.makedirs(cloud_dir, exist_ok=True)
    data_path = os.path.join(cloud_dir, "zh_index_data.py")
    with open(data_path, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            '"""Gutenberg 中文馆藏索引（tools/build_zh_index.py 生成，勿手改）。"""\n'
            "INDEX_JSON = " + json.dumps(json.dumps(
                payload, ensure_ascii=False), ensure_ascii=False) + "\n")
    return json_path, data_path


def main() -> int:
    ap = argparse.ArgumentParser(description="构建 Gutenberg 中文书本地索引")
    ap.add_argument("--source", choices=("catalog", "gutendex"),
                    default="catalog")
    ap.add_argument("--out-dir", default=PROJECT_ROOT,
                    help="输出根目录（默认项目根）")
    ap.add_argument("--catalog-file",
                    help="已下载的 pg_catalog.csv.gz 本地路径（跳过联网）")
    args = ap.parse_args()

    if args.source == "catalog":
        if args.catalog_file:
            with open(args.catalog_file, "rb") as f:
                raw = f.read()
        else:
            print("下载 %s ..." % CATALOG_URL)
            raw = _http_get(CATALOG_URL, timeout=300)
        records = records_from_catalog(raw)
    else:
        records = records_from_gutendex()

    books = build_books(records)
    json_path, data_path = write_outputs(books, args.source, args.out_dir)
    print("索引生成完成：%d 本" % len(books))
    print("  %s" % json_path)
    print("  %s" % data_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
