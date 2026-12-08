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


_SOURCE_FUNCS: dict[str, Callable] = {
    "gutenberg": search_gutenberg,
    "open_library": search_open_library,
}


def search_books(query: str, sources=("gutenberg", "open_library"),
                 limit: int = 5, session=None, timeout: int = 10) -> list[Book]:
    """按 sources 顺序聚合搜索；单源失败不阻断其他源。"""
    query = (query or "").strip()
    if not query:
        raise SearchError("搜索关键词不能为空")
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


def fetch_book(url: str, dest_path: str, session=None, timeout: int = 60,
               max_bytes: int = MAX_DOWNLOAD_BYTES) -> str:
    """下载 EPUB 到 dest_path，校验非空与大小上限，返回路径。"""
    session = session or requests
    try:
        resp = session.get(url, timeout=timeout, stream=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise SearchError("下载失败 %s: %r" % (url, exc)) from exc
    total = 0
    try:
        with open(dest_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise SearchError(
                        "下载超过大小上限 %d 字节: %s" % (max_bytes, url))
                f.write(chunk)
    except SearchError:
        # 超限不留半成品文件
        if os.path.exists(dest_path):
            os.remove(dest_path)
        raise
    if os.path.getsize(dest_path) == 0:
        raise SearchError("下载产物为空: %s" % dest_path)
    return dest_path
