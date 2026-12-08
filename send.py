# -*- coding: utf-8 -*-
"""Kindle 推送模块：SMTP_SSL 发邮件，附件为书籍文件（默认 EPUB 直推）。

亚马逊 Send to Kindle 现行支持清单含 EPUB（服务端自动转换），
MOBI 已从官方文档移除，因此默认链路不再需要本地 Calibre 转换。
smtp_factory 可注入：单测传 fake 工厂捕获登录/发信调用，不碰真实网络；
生产默认 smtplib.SMTP_SSL，凭据全部来自 Config（环境变量）。
"""
from __future__ import annotations

import mimetypes
import os
import smtplib
from email.message import EmailMessage

from config import Config


class SendError(RuntimeError):
    """邮件推送失败"""


def build_message(config: Config, book_path: str, title: str) -> EmailMessage:
    """构造邮件（纯函数，单测可直接校验 header/附件，无需 SMTP）。"""
    if not os.path.exists(book_path):
        raise SendError("附件不存在: %s" % book_path)

    msg = EmailMessage()
    msg["From"] = config.smtp_user
    msg["To"] = config.kindle_address
    prefix = getattr(config, "email_subject_prefix", "kindle-librarian")
    msg["Subject"] = "%s: %s" % (prefix, title)
    msg.set_content(
        "Book: %s\nDelivered by kindle-librarian.\n" % title)

    # 本机 mimetypes 对 .epub 可能只给 application/epub，归一到标准 MIME
    if os.path.splitext(book_path)[1].lower() == ".epub":
        ctype = "application/epub+zip"
    else:
        ctype, _ = mimetypes.guess_type(book_path)
    maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
    with open(book_path, "rb") as f:
        data = f.read()
    msg.add_attachment(
        data,
        maintype=maintype,
        subtype=subtype,
        filename=os.path.basename(book_path),
    )
    return msg


def send_to_kindle(config: Config, book_path: str, title: str,
                   smtp_factory=None) -> dict:
    """登录 SMTP 并发送。返回 {"to": ..., "subject": ...} 便于测试断言。"""
    msg = build_message(config, book_path, title)
    smtp_factory = smtp_factory or (
        lambda host, port: smtplib.SMTP_SSL(host, port, timeout=30))

    client = None
    try:
        client = smtp_factory(config.smtp_host, config.smtp_port)
        client.login(config.smtp_user, config.smtp_password)
        client.send_message(msg)
    except smtplib.SMTPException as exc:
        raise SendError("SMTP 发送失败: %r" % exc) from exc
    except OSError as exc:
        raise SendError("SMTP 连接失败: %r" % exc) from exc
    finally:
        if client is not None and hasattr(client, "quit"):
            try:
                client.quit()
            except smtplib.SMTPException:
                pass

    return {"to": config.kindle_address, "subject": msg["Subject"]}
