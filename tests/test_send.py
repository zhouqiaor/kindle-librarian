# -*- coding: utf-8 -*-
import os
import sys
import smtplib
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from send import SendError, build_message, send_to_kindle
from epub_factory import make_minimal_epub


def make_config():
    return Config(
        smtp_host="smtp.126.com",
        smtp_port=465,
        smtp_user="sender@example.com",
        smtp_password="fake-auth-code",
        kindle_address="yourname@kindle.com",
        ebook_convert="",
    )


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.logins = []
        self.sent = []
        self.quitted = False
        FakeSMTP.instances.append(self)

    def login(self, user, password):
        self.logins.append((user, password))

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        self.quitted = True


class TestSend(unittest.TestCase):

    def setUp(self):
        FakeSMTP.instances.clear()
        self.tmp = os.path.join(os.path.dirname(__file__), "_tmp_send")
        os.makedirs(self.tmp, exist_ok=True)
        self.epub = make_minimal_epub(os.path.join(self.tmp, "book.epub"))

    def tearDown(self):
        for f in os.listdir(self.tmp):
            os.remove(os.path.join(self.tmp, f))
        os.rmdir(self.tmp)

    def test_build_message_headers_and_epub_attachment(self):
        cfg = make_config()
        msg = build_message(cfg, self.epub, "Test Title")
        self.assertEqual(msg["From"], "sender@example.com")
        self.assertEqual(msg["To"], "yourname@kindle.com")
        self.assertEqual(msg["Subject"], "kindle-librarian: Test Title")
        self.assertNotIn("WeChat", msg["Subject"])

    def test_subject_prefix_configurable(self):
        import dataclasses
        cfg = dataclasses.replace(make_config(),
                                  email_subject_prefix="my-shelf")
        msg = build_message(cfg, self.epub, "T")
        self.assertEqual(msg["Subject"], "my-shelf: T")
        attachments = [p for p in msg.iter_attachments()]
        self.assertEqual(len(attachments), 1)
        part = attachments[0]
        self.assertEqual(part.get_filename(), "book.epub")
        self.assertEqual(part.get_content_type(), "application/epub+zip")

    def test_build_message_missing_file_raises(self):
        with self.assertRaises(SendError):
            build_message(make_config(), os.path.join(self.tmp, "x.epub"), "T")

    def test_send_logs_in_and_sends_via_factory(self):
        cfg = make_config()
        result = send_to_kindle(cfg, self.epub, "Test Title",
                                smtp_factory=FakeSMTP)
        self.assertEqual(len(FakeSMTP.instances), 1)
        smtp = FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.126.com", 465))
        self.assertEqual(smtp.logins,
                         [("sender@example.com", "fake-auth-code")])
        self.assertEqual(len(smtp.sent), 1)
        self.assertTrue(smtp.quitted)
        self.assertEqual(result["to"], "yourname@kindle.com")

    def test_smtp_auth_failure_wrapped(self):
        class BadSMTP(FakeSMTP):
            def login(self, user, password):
                raise smtplib.SMTPAuthenticationError(
                    535, b"Error: authentication failed")

        with self.assertRaises(SendError) as ctx:
            send_to_kindle(make_config(), self.epub, "T",
                           smtp_factory=BadSMTP)
        self.assertIn("535", str(ctx.exception))

    def test_connection_error_wrapped(self):
        def dead_factory(host, port):
            raise OSError("network unreachable")

        with self.assertRaises(SendError):
            send_to_kindle(make_config(), self.epub, "T",
                           smtp_factory=dead_factory)

    def test_real_credential_absent_in_repo_config(self):
        """护栏：测试夹具里的密码必须是假值"""
        self.assertEqual(make_config().smtp_password, "fake-auth-code")


if __name__ == "__main__":
    unittest.main(verbosity=2)
