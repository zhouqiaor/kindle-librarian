# -*- coding: utf-8 -*-
"""email_runner 离线单测：fake 接收器/流水线，不连 IMAP/SMTP、不发信。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from email_runner import handle_queries, result_body, run_forever
from pipeline import PipelineResult
from receiver_email import EmailQuery, ReceiverError
from search import Book


def ok_result():
    return PipelineResult(
        True, "done", "已推送",
        book=Book("Sherlock Holmes", "Doyle", "gutenberg",
                  "https://x/1.epub"),
        book_path="/tmp/1.epub")


def fail_result():
    return PipelineResult(False, "search", "未找到", error="no result")


class FakeReceiver:
    def __init__(self, batches, poll_error=None):
        self.batches = list(batches)
        self.poll_error = poll_error
        self.replies = []
        self.poll_calls = 0

    def poll(self):
        self.poll_calls += 1
        if self.poll_error is not None:
            raise self.poll_error
        if self.batches:
            return self.batches.pop(0)
        return []

    def reply(self, to_addr, subject, body):
        self.replies.append((to_addr, subject, body))


class FakePipeline:
    def __init__(self, result=None):
        self.result = result or ok_result()
        self.queries = []

    def run(self, query):
        self.queries.append(query)
        return self.result


class TestResultBody(unittest.TestCase):

    def test_success_and_failure_text(self):
        body = result_body(ok_result())
        self.assertIn("Sherlock Holmes", body)
        self.assertIn("gutenberg", body)
        bad = result_body(fail_result())
        self.assertIn("search", bad)
        self.assertIn("no result", bad)


class TestHandleQueries(unittest.TestCase):

    def test_each_query_runs_pipeline_and_replies(self):
        q1 = EmailQuery("1", "sherlock holmes", "me@126.com")
        q2 = EmailQuery("2", "pride", "me@126.com")
        receiver = FakeReceiver([[q1, q2]])
        pipeline = FakePipeline()
        outcomes = handle_queries(receiver, pipeline, [q1, q2])
        self.assertEqual(pipeline.queries, ["sherlock holmes", "pride"])
        self.assertEqual(len(receiver.replies), 2)
        self.assertEqual(receiver.replies[0][0], "me@126.com")
        self.assertEqual(receiver.replies[0][1], "sherlock holmes")
        self.assertIn("✅", receiver.replies[0][2])
        self.assertEqual([o[0] for o in outcomes], [q1, q2])
        self.assertTrue(all(o[1].success for o in outcomes))

    def test_failure_still_sends_reply(self):
        q = EmailQuery("1", "nonsense", "me@126.com")
        receiver = FakeReceiver([[q]])
        pipeline = FakePipeline(fail_result())
        handle_queries(receiver, pipeline, [q])
        self.assertIn("❌", receiver.replies[0][2])


class TestRunForever(unittest.TestCase):

    def test_once_processes_one_batch(self):
        q = EmailQuery("1", "sherlock holmes", "me@126.com")
        receiver = FakeReceiver([[q]])
        pipeline = FakePipeline()
        rc = run_forever(config=None, once=True,
                         receiver=receiver, pipeline=pipeline)
        self.assertEqual(rc, 0)
        self.assertEqual(receiver.poll_calls, 1)
        self.assertEqual(pipeline.queries, ["sherlock holmes"])
        self.assertEqual(len(receiver.replies), 1)

    def test_receiver_error_does_not_kill_loop_in_once_mode(self):
        receiver = FakeReceiver([], poll_error=ReceiverError("imap down"))
        rc = run_forever(config=None, once=True,
                         receiver=receiver, pipeline=FakePipeline())
        self.assertEqual(rc, 0)  # 异常被吞掉，循环存活
        self.assertEqual(receiver.poll_calls, 1)
        self.assertEqual(receiver.replies, [])

    def test_loop_sleeps_interval_between_polls(self):
        sleeps = []

        def sleeper(seconds):
            sleeps.append(seconds)
            raise StopIteration  # 首轮 poll 后、次轮前打断，验证轮询节奏

        receiver = FakeReceiver([[], []])
        with self.assertRaises(StopIteration):
            run_forever(config=None, interval=7.0,
                        receiver=receiver, pipeline=FakePipeline(),
                        sleeper=sleeper)
        self.assertEqual(receiver.poll_calls, 1)
        self.assertEqual(sleeps, [7.0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
