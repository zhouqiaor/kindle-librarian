# -*- coding: utf-8 -*-
"""配置模块：所有敏感信息只走环境变量，禁止硬编码（AGENTS.md 红线）。

必需环境变量：
  KINDLE_SMTP_PASSWORD   126 邮箱 SMTP 授权码
可选环境变量（带默认值）：
  KINDLE_SMTP_HOST       默认 smtp.126.com
  KINDLE_SMTP_PORT       默认 465 (SSL)
  KINDLE_SMTP_USER       发件邮箱
  KINDLE_ADDRESS         完整 Kindle 收件地址，如 yourname@kindle.com
  KINDLE_EBOOK_CONVERT   ebook-convert 可执行文件路径
  KINDLE_SEARCH_TIMEOUT  搜索请求超时秒数，默认 10
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

DEFAULT_CALIBRE_PATHS = (
    r"C:\Program Files\Calibre2\ebook-convert.exe",
    r"C:\Program Files\Calibre\ebook-convert.exe",
)


class ConfigError(RuntimeError):
    """配置缺失或非法"""


def _detect_ebook_convert() -> str:
    found = shutil.which("ebook-convert")
    if found:
        return found
    for p in DEFAULT_CALIBRE_PATHS:
        if os.path.exists(p):
            return p
    return ""  # 延迟报错：不跑转换模块时不强制要求安装 Calibre


@dataclass(frozen=True)
class Config:
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    kindle_address: str
    ebook_convert: str
    search_timeout: int = 10
    # IMAP 邮件触发入口（免登录微信）；默认从 SMTP 派生，复用同一授权码
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    trigger_senders: tuple = ()
    # 邮件主题前缀：非微信入口语义中立，可用 KINDLE_EMAIL_SUBJECT_PREFIX 覆盖
    email_subject_prefix: str = "kindle-librarian"

    def __post_init__(self):
        if "@kindle.com" not in self.kindle_address:
            raise ConfigError(
                "KINDLE_ADDRESS 必须是完整的 xxx@kindle.com 地址")
        if self.smtp_port <= 0 or self.smtp_port > 65535:
            raise ConfigError("SMTP 端口非法: %s" % self.smtp_port)
        if self.imap_port <= 0 or self.imap_port > 65535:
            raise ConfigError("IMAP 端口非法: %s" % self.imap_port)


def load_config(env: dict | None = None) -> Config:
    """从环境映射构造 Config；env 注入便于单测，不传则读 os.environ。"""
    env = os.environ if env is None else env

    password = env.get("KINDLE_SMTP_PASSWORD", "").strip()
    if not password:
        raise ConfigError("缺少必需环境变量 KINDLE_SMTP_PASSWORD（126 SMTP 授权码）")

    user = env.get("KINDLE_SMTP_USER", "").strip()
    if not user:
        raise ConfigError("缺少必需环境变量 KINDLE_SMTP_USER（发件邮箱）")

    port_raw = env.get("KINDLE_SMTP_PORT", "465")
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise ConfigError("KINDLE_SMTP_PORT 必须是整数，收到: %r" % port_raw) from exc

    smtp_host = env.get("KINDLE_SMTP_HOST", "smtp.126.com").strip()
    # IMAP 默认主机：smtp.126.com -> imap.126.com（网易系同构，可被 env 覆盖）
    default_imap_host = (
        "imap." + smtp_host[len("smtp."):]
        if smtp_host.startswith("smtp.") else smtp_host)
    senders_raw = env.get("KINDLE_TRIGGER_SENDERS", "").strip()
    trigger_senders = tuple(
        s.strip().lower() for s in senders_raw.split(",") if s.strip()
    ) or (user.lower(),)

    return Config(
        smtp_host=smtp_host,
        smtp_port=port,
        smtp_user=user,
        smtp_password=password,
        kindle_address=env.get("KINDLE_ADDRESS", "").strip(),
        ebook_convert=env.get("KINDLE_EBOOK_CONVERT", "").strip()
        or _detect_ebook_convert(),
        search_timeout=int(env.get("KINDLE_SEARCH_TIMEOUT", "10")),
        imap_host=env.get("KINDLE_IMAP_HOST", default_imap_host).strip(),
        imap_port=int(env.get("KINDLE_IMAP_PORT", "993")),
        imap_user=env.get("KINDLE_IMAP_USER", "").strip() or user,
        imap_password=env.get("KINDLE_IMAP_PASSWORD", "").strip() or password,
        imap_folder=env.get("KINDLE_IMAP_FOLDER", "INBOX").strip(),
        trigger_senders=trigger_senders,
        email_subject_prefix=env.get(
            "KINDLE_EMAIL_SUBJECT_PREFIX", "kindle-librarian").strip()
        or "kindle-librarian",
    )
