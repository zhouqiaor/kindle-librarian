# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import (
    BotState, WeChatKindleBot, _normalize_text, load_dotenv, parse_query,
)
from pipeline import PipelineResult
from search import Book
from wx_uia import WxLoggedOut, WxMessage


class FakeClient:
    def __init__(self, target="文件传输助手"):
        self.target_chat = target
        self.opened = []
        self.sent = []

    def open_chat(self, name):
        self.opened.append(name)

    def ensure_client(self):
        pass

    def send_text(self, text):
        self.sent.append(text)

    def read_messages(self):
        return []


class LoggedOutClient(FakeClient):
    def ensure_client(self):
        raise WxLoggedOut("等待扫码")


class FakePipeline:
    def __init__(self, result=None, fail=False):
        self.queries = []
        self._result = result
        self.fail = fail

    def run(self, query):
        self.queries.append(query)
        if self.fail:
            return PipelineResult(False, "send", "boom", error="535 auth")
        if self._result:
            return self._result
        return PipelineResult(
            True, "done", "已推送",
            book=Book("Sherlock Holmes", "Doyle", "gutenberg",
                      "https://x/1.epub"),
            book_path="/tmp/1.epub")


def msg(text, is_self=False):
    return WxMessage(text=text, is_self_side=is_self)


class TestParseQuery(unittest.TestCase):

    def test_book_query(self):
        self.assertEqual(parse_query("sherlock holmes"),
                         ("book", "sherlock holmes"))

    def test_commands(self):
        self.assertEqual(parse_query("/ping")[0], "ping")
        self.assertEqual(parse_query("/help")[0], "help")
        self.assertEqual(parse_query("/?")[0], "help")
        self.assertEqual(parse_query("/frobnicate"), ("unknown", "/frobnicate"))
        self.assertEqual(parse_query("   "), ("empty", ""))


class TestBotHandling(unittest.TestCase):

    def setUp(self):
        self.client = FakeClient()
        self.pipe = FakePipeline()
        self.bot = WeChatKindleBot(self.client, self.pipe, BotState())

    def test_first_round_primes_baseline_no_replies(self):
        replies = self.bot.handle_messages([msg("历史消息")])
        self.assertEqual(replies, [])
        self.assertEqual(self.client.sent, [])

    def test_book_query_runs_pipeline_and_replies(self):
        self.bot.handle_messages([msg("old")])  # 基线
        replies = self.bot.handle_messages([msg("old"), msg("pride")])
        self.assertEqual(self.pipe.queries, ["pride"])
        self.assertEqual(len(replies), 1)
        self.assertIn("Sherlock Holmes", replies[0])
        self.assertIn("✅", replies[0])

    def test_pipeline_failure_replies_error(self):
        bot = WeChatKindleBot(FakeClient(), FakePipeline(fail=True), BotState())
        bot.handle_messages([msg("old")])
        replies = bot.handle_messages([msg("pride")])
        self.assertIn("❌", replies[0])
        self.assertIn("535", replies[0])

    def test_ping_and_help(self):
        self.bot.handle_messages([msg("old")])
        replies = self.bot.handle_messages([msg("/ping"), msg("/help")])
        self.assertEqual(replies[0], "pong")
        self.assertIn("用法", replies[1])

    def test_unknown_command(self):
        self.bot.handle_messages([msg("old")])
        replies = self.bot.handle_messages([msg("/frob")])
        self.assertIn("未知指令", replies[0])

    def test_dedup_same_message_handled_once(self):
        self.bot.handle_messages([msg("old")])
        first = self.bot.handle_messages([msg("old"), msg("pride")])
        second = self.bot.handle_messages([msg("old"), msg("pride")])
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(self.pipe.queries, ["pride"])

    def test_bot_own_reply_does_not_trigger_itself(self):
        self.bot.handle_messages([msg("old")])
        replies = self.bot.handle_messages([msg("pride")])
        self.assertEqual(len(replies), 1)
        # 下一轮读到机器人自己发出的回复文本（右侧气泡），不得再触发
        again = self.bot.handle_messages(
            [msg("old"), msg(replies[0], is_self=True)])
        self.assertEqual(again, [])
        self.assertEqual(self.pipe.queries, ["pride"])

    def test_empty_message_ignored(self):
        self.bot.handle_messages([msg("old")])
        self.assertEqual(self.bot.handle_messages([msg("  ")]), [])

    def test_run_forever_survives_logged_out(self):
        # 登出（需扫码）不应让轮询进程崩掉；once 模式跑完一轮即退
        bot = WeChatKindleBot(LoggedOutClient(), FakePipeline(), BotState())
        bot.run_forever(interval=0.01, once=True)  # 不抛异常即通过

    def test_run_forever_calls_ensure_client_then_opens_chat(self):
        client = FakeClient()
        bot = WeChatKindleBot(client, FakePipeline(), BotState())
        bot.run_forever(interval=0.01, once=True)
        self.assertEqual(client.opened, [client.target_chat])


class TestNormalizeText(unittest.TestCase):

    def test_strips_punctuation_spaces_and_lowercases(self):
        self.assertEqual(_normalize_text("wkk-selftest 224 859"),
                         "wkk" + "selftest224859")
        self.assertEqual(_normalize_text("WKK-SelfTest"), "wkk" + "selftest")

    def test_ocr_noise_substring_match(self):
        # OCR 把空格/冒号读乱，归一化后探针前缀仍是回读文本的子串
        probe_head = _normalize_text("wkk-selftest")
        readback = _normalize_text("wkk-selftest  22485g")  # 末位噪声
        self.assertIn(probe_head, readback)


class TestLoadDotenv(unittest.TestCase):

    def test_loads_keys_without_overriding_existing(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# comment\nKEY_A=value1\nKEY_B='quoted'\n")
            os.environ["KEY_A"] = "existing"
            try:
                load_dotenv(path)
                self.assertEqual(os.environ["KEY_A"], "existing")
                self.assertEqual(os.environ["KEY_B"], "quoted")
            finally:
                os.environ.pop("KEY_A", None)
                os.environ.pop("KEY_B", None)

    def test_missing_file_is_noop(self):
        load_dotenv(os.path.join(tempfile.gettempdir(), "no-such-env.env"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
