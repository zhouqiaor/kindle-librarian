#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kindle-librarian：零依赖查书/取书/推书脚本（WorkBuddy 云端 skill 执行体）。

全流程：Gutenberg OPDS 资源检索 → EPUB 下载校验 → SMTP_SSL 直推 Kindle。
仅用 Python 3 标准库，脱离本项目的 requests/uiautomation 依赖，
可在任意云端沙箱单文件运行。

凭据只从环境变量读，禁止写进本文件/SKILL.md/对话：
  KINDLE_SMTP_USER / KINDLE_SMTP_PASSWORD / KINDLE_ADDRESS
用法：
  python librarian.py --check                  # 仅检查凭据与连通性前置，不回显密钥
  python librarian.py --search-only "sherlock" # 只查资源，不下载不发信，无需凭据
  python librarian.py "sherlock holmes"        # 查书 → 获取 → 推送 全流程
输出：末行为人类可读结果；退出码 0 成功 / 2 缺凭据 / 3 搜书失败 / 4 投递失败。
"""
from __future__ import annotations

import json
import os
import re
import smtplib
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.message import EmailMessage

BASE = "https://www.gutenberg.org"
SEARCH_URL = BASE + "/ebooks/search.opds/"
ATOM = {"atom": "http://www.w3.org/2005/Atom"}
BOOK_ID_RE = re.compile(r"/ebooks/(\d+)\.opds")
GUTENBERG_EPUB_RE = re.compile(r"gutenberg\.org/ebooks/(\d+)\.epub")
CJK_RE = re.compile(r"[一-鿿]")  # CJK 统一表意文字主区 U+4E00..U+9FFF
# 主站故障时的公开镜像（与桌面端 search.mirror_candidates 同序，真机 HEAD 200 验证）
MIRROR_BASES = (
    "https://gutenberg.pglaf.org/cache/epub/{gid}/pg{gid}.epub",
    "https://mirror.cs.odu.edu/gutenberg-epub/{gid}/pg{gid}.epub",
)
TIMEOUT = 20
MAX_BYTES = 40 * 1024 * 1024  # 拒绝超大文件，避免云沙箱内存/流量失控


class PushError(RuntimeError):
    pass


def maybe_load_dotenv() -> str | None:
    """环境变量缺失时，从 cwd 或脚本目录的 .env 补载（已存在的环境变量优先）。

    云端会话用注入的 secrets，不会命中本逻辑；本机技能靠项目目录 .env 运行。
    禁止把 .env 放进技能目录（云同步可能上传），故只查 cwd 与脚本同级。
    """
    if os.environ.get("KINDLE_SMTP_USER"):
        return None
    for path in (os.path.join(os.getcwd(), ".env"),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        return path
    return None


def config() -> tuple[str, str, str, str, int]:
    user = os.environ.get("KINDLE_SMTP_USER", "").strip()
    password = os.environ.get("KINDLE_SMTP_PASSWORD", "").strip()
    address = os.environ.get("KINDLE_ADDRESS", "").strip()
    # 市场凭据表单的可选项留空时会注入空字符串，需回退默认而非盖掉默认值
    host = os.environ.get("KINDLE_SMTP_HOST", "").strip() or "smtp.126.com"
    try:
        port = int(os.environ.get("KINDLE_SMTP_PORT", "").strip() or "465")
    except ValueError:
        raise PushError("KINDLE_SMTP_PORT 必须是整数")
    return user, password, address, host, port


def http_get(url: str, params: dict | None = None,
             accept: str = "*/*", retries: int = 3) -> bytes:
    """带有限重试的 HTTP GET（Gutenberg/Open Library 本机实测间歇 SSL EOF）。"""
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "User-Agent": "kindle-librarian/1.0",
        "Accept": accept,
    })
    last_exc = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                data = resp.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise PushError("响应体超过 %d 字节上限" % MAX_BYTES)
                return data
        except (urllib.error.URLError, OSError) as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(1 + attempt)  # 退避 1s / 2s，不做无限重试
    raise PushError("HTTP 请求失败 %s（%d 次）: %r" % (url, retries, last_exc))


def load_zh_index() -> dict:
    """加载随技能打包的中文馆藏索引（zh_index_data.py）。

    数据模块缺失（旧版单文件部署）时抛 PushError，由调用方降级到 OPDS。
    """
    try:
        from zh_index_data import INDEX_JSON
    except ImportError as exc:
        raise PushError("中文索引模块 zh_index_data 未随技能打包") from exc
    return json.loads(INDEX_JSON)


def search_zh(query: str) -> tuple[str, str] | None:
    """本地中文索引命中返回 (title, epub_url)，无命中返回 None。"""
    data = load_zh_index()
    needle = query.strip().lower()
    for rec in data.get("books", []):
        title_blob = ((rec.get("title") or "") + " "
                      + (rec.get("title_simp") or "")).lower()
        if needle in title_blob or needle in (rec.get("authors") or "").lower():
            return rec["title"], "%s/ebooks/%s.epub.noimages" % (BASE, rec["id"])
    return None


def search(query: str) -> tuple[str, str]:
    """返回 (title, epub_url)。OPDS 两级目录的真实直链构造与本地已验证实现一致。

    CJK 查询先走随包中文索引（PG 在线搜索对中文硬 404）；索引缺失或无命中
    时降级到 OPDS，保持单链路行为一致。
    """
    if CJK_RE.search(query):
        try:
            hit = search_zh(query)
        except PushError:
            hit = None  # 索引未打包，降级 OPDS（线上大概率无结果，但链路一致）
        if hit is not None:
            return hit
    xml_bytes = http_get(SEARCH_URL, {"query": query},
                         accept="application/atom+xml")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise PushError("Gutenberg OPDS XML 解析失败: %r" % exc) from exc
    for entry in root.findall("atom:entry", ATOM):
        book_id = None
        for link in entry.findall("atom:link", ATOM):
            if link.get("rel") == "subsection":
                m = BOOK_ID_RE.search(link.get("href") or "")
                if m:
                    book_id = m.group(1)
                    break
        if book_id is None:
            continue
        title_el = entry.find("atom:title", ATOM)
        title = (title_el.text or "").strip() if title_el is not None else "Unknown"
        return title or "Unknown", "%s/ebooks/%s.epub.noimages" % (BASE, book_id)
    raise PushError("Gutenberg 未找到可下载的公版书（建议换英文书名重试）")


def mirror_candidates(epub_url: str) -> list[str]:
    """主站 EPUB 直链的镜像候选（扁平布局，真机 200 验证）；非 Gutenberg 链接返回空。"""
    m = GUTENBERG_EPUB_RE.search(epub_url or "")
    if not m:
        return []
    gid = m.group(1)
    return [tpl.format(gid=gid) for tpl in MIRROR_BASES]


def download(epub_url: str, dest: str) -> None:
    """主站失败（网络/404/非 zip）按镜像顺序兜底；全部失败抛最后一个错误。"""
    last_exc: PushError | None = None
    for url in [epub_url] + mirror_candidates(epub_url):
        try:
            data = http_get(url, accept="application/epub+zip")
        except PushError as exc:  # http_get 已做同址退避重试，这里换镜像
            last_exc = exc
            continue
        if len(data) < 1024 or not data.startswith(b"PK"):
            last_exc = PushError("下载内容不是合法 EPUB（zip 头校验失败）: %s" % url)
            continue
        with open(dest, "wb") as f:
            f.write(data)
        return
    raise last_exc if last_exc else PushError("下载失败: %s" % epub_url)


def build_message(user: str, address: str, title: str, path: str) -> EmailMessage:
    prefix = (os.environ.get("KINDLE_EMAIL_SUBJECT_PREFIX", "").strip()
              or "kindle-librarian")
    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = address
    msg["Subject"] = "%s: %s" % (prefix, title)
    msg.set_content("Book: %s\nDelivered by kindle-librarian cloud skill.\n" % title)
    with open(path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application",
                           subtype="epub+zip",
                           filename=os.path.basename(path))
    return msg


def deliver(user: str, password: str, address: str, host: str, port: int,
            title: str, path: str) -> None:
    msg = build_message(user, address, title, path)
    client = None
    try:
        client = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT)
        client.login(user, password)
        client.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise PushError("SMTP 投递失败: %r" % exc) from exc
    finally:
        if client is not None:
            try:
                client.quit()
            except smtplib.SMTPException:
                pass


def _setup_console() -> None:
    """Windows GBK 控制台无法编码 emoji/特殊符号，放宽 errors 避免 UnicodeEncodeError；
    Linux/UTF-8 环境无影响，中文在 GBK 下仍可正常输出。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str]) -> int:
    _setup_console()
    maybe_load_dotenv()
    if "--check" in argv:
        user, password, address, _, _ = config()
        missing = [name for name, value in (
            ("KINDLE_SMTP_USER", user), ("KINDLE_SMTP_PASSWORD", password),
            ("KINDLE_ADDRESS", address)) if not value]
        if missing:
            print("❌ 缺少环境变量: %s（请勿写入脚本或对话）" % ", ".join(missing))
            return 2
        print("✅ 凭据已就绪（不回显任何值）")
        return 0
    query = " ".join(a for a in argv if not a.startswith("--")).strip()
    if not query:
        print("用法: python librarian.py \"书名\"  |  python librarian.py --check  |  "
              "python librarian.py --search-only \"书名\"")
        return 3
    if "--search-only" in argv:
        # 资源发现验证：只跑 OPDS 检索，不下载、不发信、不读凭据
        try:
            title, url = search(query)
        except PushError as exc:
            print("❌ %s" % exc)
            return 3
        print("🔎 命中：《%s》" % title)
        print(url)
        return 0
    try:
        user, password, address, host, port = config()
        missing = [n for n, v in (("KINDLE_SMTP_USER", user),
                                  ("KINDLE_SMTP_PASSWORD", password),
                                  ("KINDLE_ADDRESS", address)) if not v]
        if missing:
            print("❌ 缺少环境变量: %s（请勿写入脚本或对话）" % ", ".join(missing))
            return 2
        title, url = search(query)
        with tempfile.TemporaryDirectory() as workdir:
            path = os.path.join(workdir, "book.epub")
            download(url, path)
            deliver(user, password, address, host, port, title, path)
        print("✅ 已推送至 Kindle：《%s》 来源：gutenberg" % title)
        return 0
    except PushError as exc:
        print("❌ %s" % exc)
        return 4 if "SMTP" in str(exc) else 3


def cli_main() -> int:
    """PyPI console-script 入口（uvx --from kindle-librarian kindle-librarian "书名"）。"""
    return main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
