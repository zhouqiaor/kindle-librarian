# -*- coding: utf-8 -*-
"""搜索与下载模块。

两个数据源：
  - Gutenberg 官网 OPDS（两级目录，gutendex.com 第三方 API 在本机网络超时）：
    一级搜索 feed 只给每本书的子目录 /ebooks/{id}.opds，EPUB 稳定直链按
    官方约定构造 /ebooks/{id}.epub.noimages（已对真机 HEAD 200 验证），主用源
  - Open Library：元数据覆盖广，但多数无 EPUB 直链，作为补充源
所有 HTTP 调用走可注入的 session，单测传入 fake session 即可完全离线。
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable

import requests

GUTENBERG_BASE = "https://www.gutenberg.org"
GUTENBERG_OPDS_URL = GUTENBERG_BASE + "/ebooks/search.opds/"
OPENLIBRARY_URL = "https://openlibrary.org/search.json"
# 与 workbuddy_cloud/librarian.py 的 MAX_BYTES 对齐：防止异常大文件撑爆磁盘/沙箱
MAX_DOWNLOAD_BYTES = 40 * 1024 * 1024

# 中文馆藏本地索引（tools/build_zh_index.py 构建，季度刷新）：
# PG 在线 OPDS/HTML 搜索对 CJK 关键词硬 404，发现走索引、收购仍走官方直链
_ZH_INDEX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "gutenberg_zh_index.json")
_zh_index_cache: dict | None = None
_CJK_RE = re.compile(r"[一-鿿]")  # CJK 统一表意文字主区 U+4E00..U+9FFF

DEFAULT_SOURCES = ("gutenberg", "open_library")
CJK_SOURCES = ("gutenberg_zh", "gutenberg", "open_library")

# 主站故障时的公开镜像（仅对 gutenberg.org EPUB 直链生效）
PGLAF_MIRROR_BASE = "https://gutenberg.pglaf.org"
ODU_MIRROR_BASE = "https://mirror.cs.odu.edu/gutenberg-epub"
_GUTENBERG_EPUB_RE = re.compile(r"gutenberg\.org/ebooks/(\d+)\.epub")

_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
_BOOK_OPDS_RE = re.compile(r"/ebooks/(\d+)\.opds")


class SearchError(RuntimeError):
    """搜索请求失败"""


@dataclass
class Book:
    title: str
    author: str
    source: str                      # "gutenberg" | "open_library"
    download_url: str | None = None  # 真实 EPUB 直链；OL 通常为 None
    meta: dict = field(default_factory=dict)


def _http_get(url: str, params: dict, session, timeout: int) -> requests.Response:
    session = session or requests
    try:
        resp = session.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        return resp
    except requests.RequestException as exc:
        raise SearchError("请求失败 %s: %r" % (url, exc)) from exc


def _text(el, default: str = "Unknown") -> str:
    return el.text.strip() if el is not None and el.text else default


def _extract_book_id(entry) -> int | None:
    """从 subsection 链接或 atom:id 中提取 /ebooks/{id}.opds 书籍编号。

    一级搜索 feed 的书籍条目带 rel=subsection 的 /ebooks/{id}.opds 链接；
    Subjects/Authors 等导航条目不匹配该模式，返回 None。
    """
    for link in entry.findall("atom:link", _ATOM_NS):
        if link.get("rel") == "subsection":
            m = _BOOK_OPDS_RE.search(link.get("href") or "")
            if m:
                return int(m.group(1))
    id_el = entry.find("atom:id", _ATOM_NS)
    if id_el is not None and id_el.text:
        m = _BOOK_OPDS_RE.search(id_el.text)
        if m:
            return int(m.group(1))
    return None


def search_gutenberg(query: str, limit: int = 5,
                     session=None, timeout: int = 10) -> list[Book]:
    """解析 Gutenberg 搜索 OPDS(Atom XML)，返回带 EPUB 直链的书籍。

    实测 feed 为两级目录：一级条目不直接给收购链接，只给每本书的
    子目录 /ebooks/{id}.opds（另有 Subjects/Authors 导航条目）。
    EPUB 直链按官方稳定约定构造 /ebooks/{id}.epub.noimages。
    一级 feed 无 author 元素，作者落 "Unknown"，二级 OPDS 可补全。
    """
    resp = _http_get(GUTENBERG_OPDS_URL, {"query": query}, session, timeout)
    root = ET.fromstring(resp.content)
    books: list[Book] = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        book_id = _extract_book_id(entry)
        if book_id is None:
            continue  # 导航/分面条目（Subjects/Authors），跳过
        books.append(Book(
            title=_text(entry.find("atom:title", _ATOM_NS)),
            author=_text(entry.find("atom:author/atom:name", _ATOM_NS)),
            source="gutenberg",
            download_url=f"{GUTENBERG_BASE}/ebooks/{book_id}.epub.noimages",
            meta={"id": book_id,
                  "opds_url": f"{GUTENBERG_BASE}/ebooks/{book_id}.opds"},
        ))
        if len(books) >= limit:
            break
    return books


def search_open_library(query: str, limit: int = 5,
                        session=None, timeout: int = 10) -> list[Book]:
    """Open Library：元数据搜索，一般无直链。"""
    data = _http_get(OPENLIBRARY_URL,
                     {"q": query, "limit": limit}, session, timeout).json()
    books: list[Book] = []
    for doc in data.get("docs", [])[:limit]:
        names = doc.get("author_name") or ["Unknown"]
        books.append(Book(
            title=doc.get("title", "Unknown"),
            author=names[0],
            source="open_library",
            download_url=None,
            meta={"key": doc.get("key"),
                  "first_publish_year": doc.get("first_publish_year")},
        ))
    return books


def load_gutenberg_zh_index(index_path: str | None = None) -> dict:
    """加载随仓中文索引（进程内缓存）。可注入 path 便于测试缺失场景。"""
    global _zh_index_cache
    if _zh_index_cache is not None and index_path is None:
        return _zh_index_cache
    path = index_path or _ZH_INDEX_PATH
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as exc:
        raise SearchError("中文本地索引缺失或不可读: %s" % path) from exc
    except json.JSONDecodeError as exc:
        raise SearchError("中文本地索引解析失败: %s" % path) from exc
    if index_path is None:
        _zh_index_cache = data
    return data


def search_gutenberg_zh(query: str, limit: int = 5, session=None,
                        timeout: int = 10, *, index: dict | None = None,
                        index_path: str | None = None) -> list[Book]:
    """检索随仓 Gutenberg 中文馆藏索引（纯本地，不发 HTTP）。

    session/timeout 仅为与 _SOURCE_FUNCS 的统一签名对齐。
    标题（繁体原名 + 简体别名）命中优先于仅作者命中，同档保持索引顺序（按 PG id）。
    """
    query = (query or "").strip().lower()
    if not query:
        raise SearchError("搜索关键词不能为空")
    data = index if index is not None else load_gutenberg_zh_index(index_path)
    title_hits: list[dict] = []
    author_hits: list[dict] = []
    for rec in data.get("books", []):
        title_blob = ((rec.get("title") or "") + " "
                      + (rec.get("title_simp") or "")).lower()
        if query in title_blob:
            title_hits.append(rec)
        elif query in (rec.get("authors") or "").lower():
            author_hits.append(rec)
    books: list[Book] = []
    for rec in (title_hits + author_hits)[:limit]:
        gid = rec["id"]
        books.append(Book(
            title=rec["title"],
            author=rec.get("authors") or "Unknown",
            source="gutenberg_zh",
            download_url=f"{GUTENBERG_BASE}/ebooks/{gid}.epub.noimages",
            meta={"id": gid,
                  "opds_url": f"{GUTENBERG_BASE}/ebooks/{gid}.opds",
                  "language": "zh"},
        ))
    return books


_SOURCE_FUNCS: dict[str, Callable] = {
    "gutenberg": search_gutenberg,
    "gutenberg_zh": search_gutenberg_zh,
    "open_library": search_open_library,
}


def search_books(query: str, sources=DEFAULT_SOURCES,
                 limit: int = 5, session=None, timeout: int = 10) -> list[Book]:
    """按 sources 顺序聚合搜索；单源失败不阻断其他源。

    默认源元组下，含 CJK 字符的查询自动把 gutenberg_zh 本地索引插到最前；
    调用方显式传入 sources 时完全尊重，不做改写。
    """
    query = (query or "").strip()
    if not query:
        raise SearchError("搜索关键词不能为空")
    if sources is DEFAULT_SOURCES and _CJK_RE.search(query):
        sources = CJK_SOURCES
    results: list[Book] = []
    for source in sources:
        func = _SOURCE_FUNCS.get(source)
        if func is None:
            continue
        try:
            results.extend(func(query, limit=limit, session=session, timeout=timeout))
        except SearchError:
            continue  # 单源网络故障容错
    return results


def first_downloadable(books: list[Book]) -> Book | None:
    """挑出第一本带 EPUB 直链的书。"""
    return next((b for b in books if b.download_url), None)


_ACQ_REL = "http://opds-spec.org/acquisition"


def resolve_epub_url(book: Book, session=None, timeout: int = 10) -> str:
    """拉取二级 OPDS（/ebooks/{id}.opds）校验真实 EPUB acquisition 链接。

    实测 feed 的 acquisition 条目含多种格式，优先 noimages EPUB（与约定直链一致），
    其次任意 application/epub+zip；相对路径按 GUTENBERG_BASE 解析。
    任何网络/解析异常都回退 Book.download_url 约定直链，不阻断主链路。
    """
    fallback = book.download_url or ""
    opds_url = (book.meta or {}).get("opds_url")
    if not opds_url:
        return fallback
    try:
        resp = _http_get(opds_url, None, session, timeout)
        root = ET.fromstring(resp.content)
    except (SearchError, ET.ParseError):
        return fallback
    epub_hrefs: list[str] = []
    for link in root.iter("{%s}link" % _ATOM_NS["atom"]):
        if link.get("rel") != _ACQ_REL or link.get("type") != "application/epub+zip":
            continue
        href = link.get("href")
        if href:
            epub_hrefs.append(urllib.parse.urljoin(GUTENBERG_BASE + "/", href))
    if not epub_hrefs:
        return fallback
    noimages = next((u for u in epub_hrefs if ".epub.noimages" in u), None)
    return noimages or epub_hrefs[0]


def mirror_candidates(url: str) -> list[str]:
    """主站 EPUB 直链对应的公开镜像候选（按兜底顺序）；非 Gutenberg 链接返回空。

    两镜像均已真机 HEAD 200 验证（#24264 三源 Content-Length 同为 1151583）：
      - pglaf 扁平 cache 布局 /cache/epub/{id}/pg{id}.epub
      - ODU 扁平书号目录 /gutenberg-epub/{id}/pg{id}.epub
    """
    m = _GUTENBERG_EPUB_RE.search(url or "")
    if not m:
        return []
    gid = m.group(1)
    return [
        f"{PGLAF_MIRROR_BASE}/cache/epub/{gid}/pg{gid}.epub",
        f"{ODU_MIRROR_BASE}/{gid}/pg{gid}.epub",
    ]


def _download_one(url: str, dest_path: str, session, timeout: int,
                  max_bytes: int) -> None:
    try:
        resp = session.get(url, timeout=timeout, stream=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise SearchError("下载失败 %s: %r" % (url, exc)) from exc
    total = 0
    with open(dest_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise SearchError(
                    "下载超过大小上限 %d 字节: %s" % (max_bytes, url))
            f.write(chunk)
    if os.path.getsize(dest_path) == 0:
        raise SearchError("下载产物为空: %s" % dest_path)


def fetch_book(url: str, dest_path: str, session=None, timeout: int = 60,
               max_bytes: int = MAX_DOWNLOAD_BYTES) -> str:
    """下载 EPUB 到 dest_path，校验非空与大小上限，返回路径。

    主站失败（连接错误/404/空文件/超限）时按 mirror_candidates 顺序兜底，
    每次尝试前清理半成品；全部失败才抛最后一个 SearchError。
    """
    session = session or requests
    last_exc: SearchError | None = None
    for candidate in [url] + mirror_candidates(url):
        try:
            _download_one(candidate, dest_path, session, timeout, max_bytes)
            return dest_path
        except SearchError as exc:
            last_exc = exc
            if os.path.exists(dest_path):
                os.remove(dest_path)  # 不留半成品，再试下一个候选
    raise last_exc  # type: ignore[misc]
