# -*- coding: utf-8 -*-
"""wx_uia 适配器离线单测：Fake UIA 树 + 假 OCR TSV，不依赖真实微信客户端。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wx_uia import (
    WeChatClient, WxUiaError, WxLoggedOut, WxMessage,
    parse_ocr_tsv, group_lines, lines_to_messages,
    join_ocr_words, is_timestamp_line, has_word_chars,
    CHAT_NAME_LABEL, MESSAGE_LIST, INPUT_FIELD, SESSION_LIST,
    MAIN_WINDOW, LOGIN_WINDOW,
)


class Rect:
    def __init__(self, l=0, t=0, r=100, b=50):
        self.left, self.top, self.right, self.bottom = l, t, r, b

    def width(self):
        return self.right - self.left

    def height(self):
        return self.bottom - self.top


class NullControl:
    ControlTypeName = "Null"
    Name = ""
    ClassName = ""
    AutomationId = ""
    BoundingRectangle = Rect()
    NativeWindowHandle = 0

    def Exists(self, seconds=0):
        return False

    def GetChildren(self):
        return []

    def Click(self):
        pass

    def DoubleClick(self):
        pass

    def SendKeys(self, *a, **k):
        pass


class FakeControl:
    def __init__(self, ctype="GroupControl", name="", cls="",
                 auto_id="", rect=None, children=None):
        self.ControlTypeName = ctype
        self.Name = name
        self.ClassName = cls
        self.AutomationId = auto_id
        self.BoundingRectangle = rect or Rect()
        self.NativeWindowHandle = 0
        self._children = children or []
        self.clicked = 0
        self.keys = []

    def add(self, child):
        self._children.append(child)
        return child

    def Exists(self, seconds=0):
        return True

    def Click(self):
        self.clicked += 1

    def DoubleClick(self):
        self.clicked += 1

    def SendKeys(self, keys, waitTime=None):
        self.keys.append(keys)

    def GetChildren(self):
        return list(self._children)

    def _descendants(self):
        out = []
        for ch in self._children:
            out.append(ch)
            out.extend(ch._descendants())
        return out

    def _find(self, cls=None, auto_id=None, name=None):
        for d in self._descendants():
            if cls is not None and d.ClassName != cls:
                continue
            if auto_id is not None and d.AutomationId != auto_id:
                continue
            if name is not None and d.Name != name:
                continue
            return d
        return NullControl()

    def _find_all(self, cls=None):
        return [d for d in self._descendants()
                if cls is None or d.ClassName == cls]

    # uiautomation 风格查找方法
    def GroupControl(self, ClassName="", **kw):
        return self._find(cls=ClassName)

    def WindowControl(self, ClassName="", **kw):
        return self._find(cls=ClassName)

    def ListControl(self, AutomationId="", **kw):
        return self._find(auto_id=AutomationId)

    def TextControl(self, AutomationId="", **kw):
        return self._find(auto_id=AutomationId)

    def ButtonControl(self, Name="", ClassName="", foundIndex=1, **kw):
        if Name:
            return self._find(name=Name)
        matches = self._find_all(cls=ClassName)
        if 1 <= foundIndex <= len(matches):
            return matches[foundIndex - 1]
        return NullControl()

    def EditControl(self, ClassName="", AutomationId="", foundIndex=1, **kw):
        if AutomationId:
            return self._find(auto_id=AutomationId)
        matches = self._find_all(cls=ClassName)
        if 1 <= foundIndex <= len(matches):
            return matches[foundIndex - 1]
        return NullControl()


class FakeUia:
    def __init__(self, root):
        self._root = root
        self.clipboard = []

    def WindowControl(self, ClassName="", searchDepth=1):
        if self._root is None:
            return NullControl()
        return self._root if self._root.ClassName == ClassName else NullControl()

    def SetClipboardText(self, text):
        self.clipboard.append(text)


def build_chat_tree(chat_verified=True):
    """4.2.1.11 实测结构的 fake：会话列表 + 标题标签 + 消息区 + 输入框。"""
    win = FakeControl(ctype="WindowControl", name="微信",
                      cls="mmui::MainWindow", rect=Rect(0, 0, 1920, 1032))
    # 左栏
    slist = win.add(FakeControl(ctype="ListControl", auto_id=SESSION_LIST,
                                rect=Rect(60, 80, 300, 1028)))
    cell = slist.add(FakeControl(
        ctype="ListItemControl", cls="mmui::ChatSessionCell",
        auto_id="session_item_文件传输助手", name="文件传输助手",
        rect=Rect(60, 169, 300, 234)))
    # 聊天标题与消息区（打开聊天后存在）
    if chat_verified:
        win.add(FakeControl(ctype="TextControl", cls="mmui::XTextView",
                            auto_id=CHAT_NAME_LABEL, name="文件传输助手"))
        win.add(FakeControl(ctype="ListControl", cls="mmui::RecyclerListView",
                            auto_id=MESSAGE_LIST, name="消息",
                            rect=Rect(221, 80, 1916, 888)))
        win.add(FakeControl(ctype="EditControl", cls="mmui::ChatInputField",
                            auto_id=INPUT_FIELD, rect=Rect(320, 897, 1900, 976)))
    # 搜索兜底路径元素
    search = win.add(FakeControl(cls="mmui::XSearchField",
                                 rect=Rect(72, 42, 252, 70)))
    search_edit = win.add(FakeControl(
        ctype="EditControl", cls="mmui::XValidatorTextEdit",
        rect=Rect(98, 46, 224, 66)))
    pop = win.add(FakeControl(ctype="WindowControl",
                              cls="mmui::SearchContentPopover"))
    plist = pop.add(FakeControl(ctype="ListControl", auto_id="search_list"))
    contact = plist.add(FakeControl(ctype="ListItemControl",
                                    name="文件传输助手", cls="mmui::XTableCell"))
    return win, cell, contact, search, search_edit


def tsv(rows):
    return "\n".join("\t".join(str(v) for v in r) for r in rows) + "\n"


class TestOcrPureLogic(unittest.TestCase):

    def test_parse_tsv_skips_bad_rows(self):
        raw = tsv([
            (300, 100, 40, 12, "sherlock"),
            (345, 100, 30, 12, "holmes"),
            ("x", 1, 2, 3, "bad"),
            (300, 140, 20, 12, "九"),
        ])
        words = parse_ocr_tsv(raw)
        self.assertEqual([w[4] for w in words],
                         ["sherlock", "holmes", "九"])

    def test_group_lines_by_y_tolerance(self):
        words = parse_ocr_tsv(tsv([
            (300, 100, 10, 12, "a"), (320, 102, 10, 12, "b"),
            (300, 140, 10, 12, "c"),
        ]))
        lines = group_lines(words)
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(lines[0]["items"]), 2)

    def test_join_words_cjk_no_space_latin_space(self):
        self.assertEqual(join_ocr_words(["文", "件", "传", "输"]), "文件传输")
        self.assertEqual(join_ocr_words(["sherlock", "holmes"]),
                         "sherlock holmes")
        self.assertEqual(join_ocr_words(["查", "sherlock", "书"]),
                         "查sherlock书")

    def test_timestamp_filter(self):
        for t in ["22:39", "22：39", "22:39:01", "昨天 10:20",
                  "星期三", "2026-12-06", "12月6日",
                  "22： 3g", "22还g"]:  # OCR 噪声形态
            self.assertTrue(is_timestamp_line(t), t)
        for t in ["sherlock holmes", "查书", "22条消息", "a22:39x",
                  "1984", "3g", "v2"]:
            self.assertFalse(is_timestamp_line(t), t)

    def test_lines_to_messages_sides_and_merge(self):
        # 消息区 221..1916，中线 1068.5
        words = parse_ocr_tsv(tsv([
            (1000, 90, 30, 10, "10:20"),                      # 时间戳，丢弃
            (260, 120, 60, 14, "sherlock"), (326, 120, 60, 14, "holmes"),
            (260, 142, 80, 14, "second"),                    # 左气泡换行合并
            (1400, 200, 50, 14, "pong"),                     # 右气泡（自己）
            (1400, 222, 90, 14, "next"),                     # 右气泡换行合并
            (260, 320, 40, 14, "late"),                      # 间距大，新左气泡
        ]))
        lines = group_lines(words)
        msgs = lines_to_messages(lines, 221, 1916)
        self.assertEqual(len(msgs), 3)
        self.assertEqual(msgs[0].text, "sherlock holmes second")
        self.assertFalse(msgs[0].is_self_side)
        self.assertEqual(msgs[1].text, "pong next")
        self.assertTrue(msgs[1].is_self_side)
        self.assertEqual(msgs[2].text, "late")
        self.assertFalse(msgs[2].is_self_side)
        self.assertTrue(all(isinstance(m, WxMessage) for m in msgs))

    def test_punctuation_only_lines_dropped(self):
        self.assertFalse(has_word_chars("："))
        self.assertFalse(has_word_chars("：： ..."))
        self.assertTrue(has_word_chars("sherlock"))
        self.assertTrue(has_word_chars("查书"))
        words = parse_ocr_tsv(tsv([
            (1500, 100, 20, 12, "：："),                # 纯标点碎片，丢弃
            (260, 140, 60, 14, "sherlock"),
            (326, 140, 60, 14, "holmes"),
        ]))
        msgs = lines_to_messages(group_lines(words), 221, 1916)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].text, "sherlock holmes")


class TestWeChatClient(unittest.TestCase):

    def setUp(self):
        self.win, self.cell, self.contact, self.search, self.search_edit = \
            build_chat_tree()
        self.uia = FakeUia(self.win)
        self.captured = []

        def fake_runner(rect):
            self.captured.append((rect.left, rect.top,
                                  rect.right, rect.bottom))
            # 屏幕绝对坐标，一条左侧入站消息 + 一条右侧自己消息
            return tsv([
                (260, 120, 60, 14, "sherlock"),
                (326, 120, 60, 14, "holmes"),
                (1500, 300, 40, 14, "pong"),
            ])

        self.runner = fake_runner
        self.client = WeChatClient(self.uia, settle_seconds=0,
                                   ocr_runner=self.runner)

    def test_open_chat_via_session_list(self):
        self.client.open_chat("文件传输助手")
        self.assertGreaterEqual(self.cell.clicked, 1)
        self.assertEqual(self.client._current_chat, "文件传输助手")
        self.assertEqual(self.uia.clipboard, [])  # 没走搜索粘贴

    def test_open_chat_idempotent_when_verified(self):
        self.client.open_chat("文件传输助手")
        before = self.cell.clicked
        self.client.open_chat("文件传输助手")
        self.assertEqual(self.cell.clicked, before)

    def test_open_chat_search_fallback(self):
        # 删掉会话项 → 走搜索弹层
        self.cell._children = []
        self.cell.AutomationId = "session_item_other"
        client = WeChatClient(self.uia, settle_seconds=0,
                              ocr_runner=self.runner)
        client.open_chat("文件传输助手")
        self.assertGreaterEqual(self.search.clicked, 1)
        self.assertIn("文件传输助手", self.uia.clipboard)
        self.assertGreaterEqual(self.contact.clicked, 1)
        self.assertEqual(client._current_chat, "文件传输助手")

    def test_open_chat_missing_window_raises(self):
        client = WeChatClient(FakeUia(None), settle_seconds=0)
        with self.assertRaises(WxUiaError):
            client.open_chat("文件传输助手")

    def test_read_messages_via_ocr_runner(self):
        self.client.open_chat("文件传输助手")
        msgs = self.client.read_messages()
        self.assertEqual(self.captured, [(221, 80, 1916, 888)])
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0].text, "sherlock holmes")
        self.assertFalse(msgs[0].is_self_side)
        self.assertEqual(msgs[1].text, "pong")
        self.assertTrue(msgs[1].is_self_side)

    def test_read_messages_blank_ocr_returns_empty(self):
        client = WeChatClient(self.uia, settle_seconds=0,
                              ocr_runner=lambda r: "")
        client.open_chat("文件传输助手")
        self.assertEqual(client.read_messages(), [])

    def test_read_messages_raises_when_chat_not_open(self):
        win, *_ = build_chat_tree(chat_verified=False)
        client = WeChatClient(FakeUia(win), settle_seconds=0,
                              ocr_runner=self.runner)  # noqa: E116
        with self.assertRaises(WxUiaError):
            client.read_messages()

    def test_send_text_prefers_chat_input_field(self):
        self.client.open_chat("文件传输助手")
        self.client.send_text("sherlock holmes")
        inp = self.win._find(auto_id=INPUT_FIELD)
        self.assertIn("{Enter}", inp.keys)
        self.assertIn("{Ctrl}v", inp.keys)
        self.assertIn("sherlock holmes", self.uia.clipboard)

    def test_send_text_fallback_rightmost_edit(self):
        # 移除专用输入框，回退最右 XValidatorTextEdit
        for d in self.win._descendants():
            if d.AutomationId == INPUT_FIELD:
                d.AutomationId = "gone"
        self.win.add(FakeControl(ctype="EditControl",
                                 cls="mmui::XValidatorTextEdit",
                                 rect=Rect(450, 1000, 1900, 1080)))
        self.client.open_chat("文件传输助手")
        self.client.send_text("ping")
        self.assertIn("ping", self.uia.clipboard)

    def test_dump_tree_contains_message_list(self):
        self.client.open_chat("文件传输助手")
        text = self.client.dump_tree()
        self.assertIn(MESSAGE_LIST, text)
        self.assertIn("RecyclerListView", text)


class _StateControl:
    def __init__(self, present=False):
        self.present = present
        self.BoundingRectangle = Rect(0, 0, 1600, 1000)
        self.NativeWindowHandle = 0
        self.clicked = 0

    def Exists(self, seconds=0):
        return self.present

    def Click(self):
        self.clicked += 1

    def GetChildren(self):
        return []

    def SendKeys(self, *a, **k):
        pass


class _StateWindow(_StateControl):
    def __init__(self, present=False, session_list=False):
        super().__init__(present)
        self._session = session_list

    def ListControl(self, AutomationId="", **kw):
        c = _StateControl(AutomationId == SESSION_LIST and self._session)
        return c

    def ButtonControl(self, *a, **kw):
        return _StateControl(False)

    def GroupControl(self, *a, **kw):
        return _StateControl(False)

    def EditControl(self, *a, **kw):
        return _StateControl(False)


class LifecycleUia:
    def __init__(self, main, login):
        self.main = main
        self.login = login
        self.clipboard = []

    def WindowControl(self, ClassName="", searchDepth=1):
        if ClassName == MAIN_WINDOW:
            return self.main
        if ClassName == LOGIN_WINDOW:
            return self.login
        return _StateControl(False)

    def SetClipboardText(self, t):
        self.clipboard.append(t)


class TestClientLifecycle(unittest.TestCase):

    def _client(self, main, login, running, restorer=None, exe_path=None):
        launched = []

        def fake_launcher(exe):
            launched.append(exe)
            main.present = True
            main._session = True

        self.launched = launched
        kwargs = {}
        if exe_path is not None:
            kwargs["exe_path"] = exe_path
        return WeChatClient(
            LifecycleUia(main, login), settle_seconds=0,
            ocr_runner=lambda r: "",
            process_checker=lambda: running,
            launcher=fake_launcher,
            tray_restorer=restorer or (lambda: True),
            **kwargs)

    def test_status_detects_all_four_states(self):
        # ready
        c = self._client(_StateWindow(True, True), _StateControl(False), True)
        self.assertEqual(c.client_status(), "ready")
        # logged_out
        c2 = self._client(_StateWindow(True, True), _StateControl(True), True)
        self.assertEqual(c2.client_status(), "logged_out")
        # tray：进程在但主窗不在
        c3 = self._client(_StateWindow(False), _StateControl(False), True)
        self.assertEqual(c3.client_status(), "tray")
        # stopped：进程也不在
        c4 = self._client(_StateWindow(False), _StateControl(False), False)
        self.assertEqual(c4.client_status(), "stopped")

    def test_ensure_launches_when_stopped(self):
        main = _StateWindow(False)
        # 注入真实存在的临时 exe 路径，避免依赖 Windows 上的微信默认安装路径
        # （Linux/CI 上 os.path.exists(DEFAULT_WX_EXE) 必为假）
        fd, dummy_exe = tempfile.mkstemp(prefix="fake-weixin-", suffix=".exe")
        os.close(fd)
        try:
            c = self._client(main, _StateControl(False), running=False,
                             exe_path=dummy_exe)
            c.ensure_client(wait_seconds=10)
            self.assertEqual(self.launched, [dummy_exe])
            self.assertEqual(c.client_status(), "ready")
        finally:
            os.remove(dummy_exe)

    def test_ensure_restores_from_tray(self):
        main = _StateWindow(False)
        restored = []

        def restore():
            restored.append(1)
            main.present = True
            main._session = True
            return True

        c = self._client(main, _StateControl(False), running=True,
                         restorer=restore)
        c.ensure_client(wait_seconds=10)
        self.assertEqual(restored, [1])
        self.assertEqual(c.client_status(), "ready")

    def test_ensure_raises_when_logged_out(self):
        c = self._client(_StateWindow(True, True), _StateControl(True), True)
        with self.assertRaises(WxLoggedOut):
            c.ensure_client(wait_seconds=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
