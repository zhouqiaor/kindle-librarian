# -*- coding: utf-8 -*-
import os
import sys
import subprocess
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from convert import ConvertError, convert_to_mobi
from epub_factory import make_minimal_epub


class FakeCompleted:
    def __init__(self, returncode=0, stderr=""):
        self.returncode = returncode
        self.stderr = stderr


class TestConvertMock(unittest.TestCase):

    def setUp(self):
        self.tmp = os.path.join(os.path.dirname(__file__), "_tmp_convert")
        os.makedirs(self.tmp, exist_ok=True)
        self.epub = os.path.join(self.tmp, "book.epub")
        make_minimal_epub(self.epub)

    def tearDown(self):
        for f in os.listdir(self.tmp):
            os.remove(os.path.join(self.tmp, f))
        os.rmdir(self.tmp)

    def test_success_builds_expected_cmd_and_creates_output(self):
        captured = {}

        def fake_runner(cmd, capture_output, text, timeout):
            captured["cmd"] = cmd
            # 模拟 ebook-convert 生成输出文件
            with open(cmd[2], "wb") as f:
                f.write(b"MOBI")
            return FakeCompleted(0)

        out = os.path.join(self.tmp, "book.mobi")
        result = convert_to_mobi(self.epub, out,
                                 binary=r"C:\Calibre2\ebook-convert.exe",
                                 runner=fake_runner)
        self.assertEqual(result, out)
        cmd = captured["cmd"]
        # Calibre 9.x 已移除 --mobilize，命令仅三要素
        self.assertEqual(cmd, [
            r"C:\Calibre2\ebook-convert.exe", self.epub, out])

    def test_default_output_path(self):
        def fake_runner(cmd, capture_output, text, timeout):
            with open(cmd[2], "wb") as f:
                f.write(b"MOBI")
            return FakeCompleted(0)

        result = convert_to_mobi(self.epub, runner=fake_runner)
        self.assertTrue(result.endswith("book.mobi"))

    def test_missing_input_raises(self):
        with self.assertRaises(ConvertError):
            convert_to_mobi(os.path.join(self.tmp, "nope.epub"),
                            runner=lambda *a, **k: FakeCompleted(0))

    def test_nonzero_returncode_raises(self):
        with self.assertRaises(ConvertError) as ctx:
            convert_to_mobi(
                self.epub,
                runner=lambda *a, **k: FakeCompleted(1, stderr="bad format"))
        self.assertIn("bad format", str(ctx.exception))

    def test_timeout_wrapped(self):
        def slow_runner(cmd, capture_output, text, timeout):
            raise subprocess.TimeoutExpired(cmd, timeout)

        with self.assertRaises(ConvertError):
            convert_to_mobi(self.epub, runner=slow_runner)

    def test_oserror_wrapped(self):
        def missing_binary(cmd, capture_output, text, timeout):
            raise OSError("no such file")

        with self.assertRaises(ConvertError):
            convert_to_mobi(self.epub, runner=missing_binary)

    def test_empty_output_raises(self):
        def runner(cmd, capture_output, text, timeout):
            open(cmd[2], "wb").close()  # 空文件
            return FakeCompleted(0)

        with self.assertRaises(ConvertError):
            convert_to_mobi(self.epub, runner=runner)


@unittest.skipUnless(os.environ.get("RUN_INTEGRATION") == "1",
                     "真实 Calibre 集成测试，默认跳过；设 RUN_INTEGRATION=1 开启")
class TestConvertRealCalibre(unittest.TestCase):

    def test_real_epub_to_mobi(self):
        tmp = os.path.join(os.path.dirname(__file__), "_tmp_real")
        os.makedirs(tmp, exist_ok=True)
        try:
            epub = make_minimal_epub(os.path.join(tmp, "real.epub"))
            out = os.path.join(tmp, "real.mobi")
            binary = r"C:\Program Files\Calibre2\ebook-convert.exe"
            result = convert_to_mobi(epub, out, binary=binary)
            self.assertTrue(os.path.exists(result))
            self.assertGreater(os.path.getsize(result), 1000)
        finally:
            if os.path.exists(tmp):
                for f in os.listdir(tmp):
                    os.remove(os.path.join(tmp, f))
                os.rmdir(tmp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
