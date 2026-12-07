# -*- coding: utf-8 -*-
"""receiver_email 离线单测：Fake IMAP/SMTP，不碰真实网络。"""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from receiver_email import (
    EmailQuery, EmailReceiver, ReceiverError,
    clean_subject, decode_header_value, extract_address,
    is_trigger_sender, NETEASE_ID_ARGS,
)


def make_config(senders=("me@126.com",)):
    return Config(
        smtp_host="smtp.126.com", smtp_port=465,
        smtp_user="me@126.com", smtp_password="fake-auth-code",
        kindle_address="dev@kindle.com", ebook_convert="",
        imap_host="imap.126.com", imap_port=993,
        imap_user="me@126.com", imap_password="fake-auth-code",
        imap_folder="INBOX", trigger_senders=tuple(senders),
    )


def b64_encoded(text: str) -> str:
    return "=?utf-8?B?" + base64.b64encode(text.encode("utf-8")).decode() + "?="


class FakeIMAP:
    """模拟 imaplib.IMAP4_SSL 的最小行为，记录调用。"""
    def __init__(self, unseen_ids, headers):
        self._unseen = unseen_ids          # [b"1", b"2"]
        self._headers = headers            # {uid_bytes: header_bytes}
        self.logins = []
        self.id_args = None
        self.selected = None
        self.stored = []                   # (uid, flags)
        self.logged_out = False

    def login(self, user, pw):
        self.logins.append((user, pw))
        return ("OK", [b"LOGIN completed"])

    def _simple_command(self, name, *args):
        if name == "ID":
            self.id_args = args
        return ("OK", [b"ID done"])

    def select(self, folder, readonly=False):
        self.selected = (folder, readonly)
        return ("OK", [b"3"])

    def search(self, charset, criterion):
        assert criterion == "UNSEEN"
        return ("OK", [b" ".join(self._unseen)])

    def fetch(self, uid, parts):
        assert "BODY.PEEK" in parts       # 不得用 BODY 隐式置已读
        return ("OK", [(self._headers[uid], b")")])

    def store(self, uid, command, flags):
        self.stored.append((uid, command, flags))
        return ("OK", [])

    def logout(self):
        self.logged_out = True
        return ("BYE", [])


class FailingLoginIMAP(FakeIMAP):
    def login(self, user, pw):
        import imaplib
        raise imaplib.IMAP4.error("Unsafe Login")


class FakeSMTP:
    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.sent = []
        self.quit_called = False

    def login(self, user, pw):
        pass

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        self.quit_called = True


class TestPureHelpers(unittest.TestCase):

    def test_decode_plain_and_rfc2047(self):
        self.assertEqual(decode_header_value("sherlock holmes"),
                         "sherlock holmes")
        self.assertEqual(decode_header_value(b64_encoded("三体")), "三体")
        self.assertEqual(decode_header_value(None), "")

    def test_clean_subject_strips_reply_prefixes(self):
        self.assertEqual(clean_subject("Re: pride and prejudice"),
                         "pride and prejudice")
        self.assertEqual(clean_subject("FWD：1984"), "1984")
        self.assertEqual(clean_subject("Re[2]:  三体 "), "三体")
        self.assertEqual(clean_subject("plain title"), "plain title")

    def test_extract_address_and_allowlist(self):
        self.assertEqual(
            extract_address("张三 <ME@126.com>"), "me@126.com")
        self.assertEqual(extract_address("a@b.com"), "a@b.com")
        self.assertTrue(is_trigger_sender("张三 <me@126.com>",
                                          ["me@126.com", "x@y.com"]))
        self.assertFalse(is_trigger_sender("spam@evil.com", ["me@126.com"]))
        self.assertFalse(is_trigger_sender("", ["me@126.com"]))


class TestEmailReceiverPoll(unittest.TestCase):

    def _headers(self, frm, subject):
        return ("From: %s\r\nSubject: %s\r\n\r\n" % (frm, subject)).encode()

    def test_poll_returns_allowed_query_marks_seen_and_handshakes_id(self):
        headers = {
            b"1": self._headers("me@126.com", "sherlock holmes"),
            b"2": self._headers("spam@evil.com", "cheap pills"),
        }
        fake = FakeIMAP([b"1", b"2"], headers)
        receiver = EmailReceiver(make_config(), imap_factory=lambda h, p: fake)
        queries = receiver.poll()

        self.assertEqual(len(queries), 1)
        self.assertIsInstance(queries[0], EmailQuery)
        self.assertEqual(queries[0].subject, "sherlock holmes")
        self.assertEqual(queries[0].from_addr, "me@126.com")
        self.assertEqual(queries[0].uid, "1")
        # 网易 ID 握手确实发出
        self.assertEqual(fake.id_args, (NETEASE_ID_ARGS,))
        # 仅可信邮件被置已读；垃圾邮件不动
        self.assertEqual([s[0] for s in fake.stored], [b"1"])
        self.assertEqual(fake.stored[0][2], "\\Seen")
        self.assertTrue(fake.logged_out)

    def test_poll_decodes_rfc2047_chinese_subject(self):
        headers = {b"1": self._headers(
            "me@126.com", b64_encoded("傲慢与偏见"))}
        fake = FakeIMAP([b"1"], headers)
        receiver = EmailReceiver(make_config(), imap_factory=lambda h, p: fake)
        queries = receiver.poll()
        self.assertEqual(queries[0].subject, "傲慢与偏见")

    def test_poll_empty_inbox(self):
        fake = FakeIMAP([], {})
        receiver = EmailReceiver(make_config(), imap_factory=lambda h, p: fake)
        self.assertEqual(receiver.poll(), [])
        self.assertEqual(fake.stored, [])

    def test_poll_login_failure_raises_receiver_error(self):
        receiver = EmailReceiver(
            make_config(), imap_factory=lambda h, p: FailingLoginIMAP([], {}))
        with self.assertRaises(ReceiverError):
            receiver.poll()

    def test_reply_sends_plaintext_via_smtp(self):
        smtp = FakeSMTP("smtp.126.com", 465)
        receiver = EmailReceiver(
            make_config(),
            imap_factory=lambda h, p: FakeIMAP([], {}),
            smtp_factory=lambda h, p: smtp)
        receiver.reply("me@126.com", "sherlock", "已推送: Sherlock Holmes")
        self.assertEqual(len(smtp.sent), 1)
        msg = smtp.sent[0]
        self.assertEqual(msg["To"], "me@126.com")
        self.assertIn("sherlock", msg["Subject"])
        self.assertTrue(smtp.quit_called)


class TestConfigDefaults(unittest.TestCase):

    def test_imap_derived_from_smtp_and_sender_defaults_to_self(self):
        from config import load_config
        cfg = load_config({
            "KINDLE_SMTP_HOST": "smtp.163.com",
            "KINDLE_SMTP_USER": "u@163.com",
            "KINDLE_SMTP_PASSWORD": "x",
            "KINDLE_ADDRESS": "d@kindle.com",
        })
        self.assertEqual(cfg.imap_host, "imap.163.com")
        self.assertEqual(cfg.imap_user, "u@163.com")
        self.assertEqual(cfg.imap_password, "x")
        self.assertEqual(cfg.trigger_senders, ("u@163.com",))

    def test_trigger_senders_override_env(self):
        from config import load_config
        cfg = load_config({
            "KINDLE_SMTP_USER": "u@163.com",
            "KINDLE_SMTP_PASSWORD": "x",
            "KINDLE_ADDRESS": "d@kindle.com",
            "KINDLE_TRIGGER_SENDERS": "a@x.com, b@y.com",
        })
        self.assertEqual(cfg.trigger_senders, ("a@x.com", "b@y.com"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
