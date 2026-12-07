# -*- coding: utf-8 -*-
"""邮件触发入口（免登录微信）：IMAP 轮询收件箱，把可信发件人的邮件主题当查书指令。

与 v1 的 UIA+OCR 入口并列，共用同一条 BookPipeline。手机任意邮件 App 给自己的
126 邮箱发一封主题为书名的邮件即可触发，无需 PC 微信在线、无需扫码、可无头后台。

网易 126/163 特有：IMAP 登录后必须先发 IMAP ID 上报客户端身份，否则 SELECT 报
`Unsafe Login`（本机 2026-12-06 实测）。imap_factory/smtp_factory 均可注入，
单测传 fake 即可离线覆盖全部解析与轮询分支，不碰真实网络。
"""
from __future__ import annotations

import imaplib
import logging
import re
import smtplib
from dataclasses import dataclass
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parseaddr

from config import Config

logger = logging.getLogger("kindle-librarian.receiver_email")

# 让 imaplib 接受非标准 ID 命令（RFC 2971），网易强制要求
imaplib.Commands.setdefault("ID", ("AUTH", "SELECTED", "LOGOUT"))

NETEASE_ID_ARGS = '("name" "kindle-librarian" "version" "1.0" "vendor" "local")'
_SUBJECT_PREFIX_RE = re.compile(
    r"^\s*((re|fwd|fw)\s*(\[\d+\])?\s*[:：])+", re.IGNORECASE)


class ReceiverError(RuntimeError):
    """IMAP/SMTP 通道异常"""


@dataclass
class EmailQuery:
    uid: str
    subject: str          # 解码并去除 Re:/Fwd: 前缀后的纯主题（即查书关键词）
    from_addr: str        # 小写、去显示名的纯地址


# ---- 纯函数：头部解码与发件人判定（离线可测）----
def decode_header_value(raw) -> str:
    """解码 RFC 2047 邮件头（=?utf-8?B?...?= 或原生字符串）为纯文本。"""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    parts = []
    for text, charset in decode_header(raw):
        if isinstance(text, bytes):
            parts.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(text)
    return "".join(parts).strip()


def clean_subject(raw_subject) -> str:
    text = decode_header_value(raw_subject)
    return _SUBJECT_PREFIX_RE.sub("", text).strip()


def extract_address(from_header) -> str:
    """'张三 <a@b.com>' -> 'a@b.com'；裸地址原样返回，统一小写。"""
    _, addr = parseaddr(decode_header_value(from_header))
    return addr.strip().lower()


def is_trigger_sender(from_header, allowlist) -> bool:
    addr = extract_address(from_header)
    return bool(addr) and addr in {a.lower() for a in allowlist}


def _default_imap_factory(host: str, port: int):
    return imaplib.IMAP4_SSL(host, port, timeout=30)


class EmailReceiver:
    """轮询 IMAP 收件箱，产出可信发件人的查书指令；处理后标记已读，确认回信走 SMTP。"""

    def __init__(self, config: Config, imap_factory=None, smtp_factory=None):
        self.config = config
        self.imap_factory = imap_factory or _default_imap_factory
        self.smtp_factory = smtp_factory or (
            lambda host, port: smtplib.SMTP_SSL(host, port, timeout=30))

    def _connect(self):
        try:
            client = self.imap_factory(self.config.imap_host,
                                       self.config.imap_port)
            client.login(self.config.imap_user, self.config.imap_password)
            # 网易强制 ID 上报，否则后续 SELECT 报 Unsafe Login
            client._simple_command("ID", NETEASE_ID_ARGS)
            return client
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ReceiverError("IMAP 连接/登录失败: %r" % exc) from exc

    def poll(self) -> list[EmailQuery]:
        """返回本轮可信的未读指令，并把它们标记为已读（其余邮件保持原样）。"""
        client = None
        try:
            client = self._connect()
            typ, _ = client.select(self.config.imap_folder, readonly=False)
            if typ != "OK":
                raise ReceiverError("无法选择文件夹 %s" % self.config.imap_folder)
            typ, data = client.search(None, "UNSEEN")
            if typ != "OK":
                raise ReceiverError("IMAP SEARCH 失败")
            uids = data[0].split()
            queries: list[EmailQuery] = []
            for uid in uids:
                typ, msg_data = client.fetch(
                    uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
                if typ != "OK" or not msg_data or not msg_data[0]:
                    continue
                # imaplib fetch 元素为 (头部字节, b")")，数据在 [0]
                header_bytes = msg_data[0][0] if isinstance(msg_data[0], tuple) else b""
                header_text = header_bytes.decode("utf-8", errors="replace")
                from_line = next(
                    (ln for ln in header_text.splitlines()
                     if ln.lower().startswith("from:")), "")
                subject_line = next(
                    (ln for ln in header_text.splitlines()
                     if ln.lower().startswith("subject:")), "")
                from_header = from_line[len("from:"):].strip()
                raw_subject = subject_line[len("subject:"):].strip()
                if not is_trigger_sender(from_header, self.config.trigger_senders):
                    logger.debug("跳过非可信发件人: %r", from_header[:60])
                    continue
                subject = clean_subject(raw_subject)
                if not subject:
                    continue
                # 仅对采纳的邮件置已读，避免重复触发；非可信邮件不动
                client.store(uid, "+FLAGS", "\\Seen")
                queries.append(EmailQuery(
                    uid=uid.decode(), subject=subject,
                    from_addr=extract_address(from_header)))
            logger.info("IMAP 轮询：未读 %d 封，采纳指令 %d 条",
                        len(uids), len(queries))
            return queries
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ReceiverError("IMAP 轮询失败: %r" % exc) from exc
        finally:
            if client is not None and hasattr(client, "logout"):
                try:
                    client.logout()
                except imaplib.IMAP4.error:
                    pass

    def reply(self, to_addr: str, subject: str, body: str) -> None:
        """SMTP 发纯文本确认信（投递结果回执），失败不掩盖主流程异常。"""
        msg = EmailMessage()
        msg["From"] = self.config.smtp_user
        msg["To"] = to_addr
        msg["Subject"] = "Re: %s" % subject
        msg.set_content(body)
        client = None
        try:
            client = self.smtp_factory(self.config.smtp_host,
                                       self.config.smtp_port)
            client.login(self.config.smtp_user, self.config.smtp_password)
            client.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise ReceiverError("确认回信失败: %r" % exc) from exc
        finally:
            if client is not None and hasattr(client, "quit"):
                try:
                    client.quit()
                except smtplib.SMTPException:
                    pass
