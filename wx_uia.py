# -*- coding: utf-8 -*-
"""微信 PC 客户端（4.x Qt/mmui）UIA + OCR 适配器。

基于 Windows UI Automation 操作已登录的客户端，不注入、不碰协议。
消息气泡在 RecyclerListView 里虚拟化渲染，UIA 树中无节点，因此消息
读取走「UIA 定位消息区矩形 → GDI 抓屏 → Windows 内置 OCR」链路：
  - 抓屏/识别脚本 ocr_capture.ps1（System.Drawing + WinRT OcrEngine，零第三方依赖）
  - ocr_runner 可注入，单测传返回 TSV 的 fake 即可离线验证全部解析逻辑

已实测控件锚点（微信 4.2.1.9 / 4.2.1.11，两版一致）：
  主窗口         mmui::MainWindow
  会话列表       List automationId=session_list，项 session_item_<名称>
  搜索框         mmui::XSearchField（输入用 mmui::XValidatorTextEdit）
  搜索弹层       mmui::SearchContentPopover / search_list
  聊天标题       Text automationId=...current_chat_name_label
  消息区         List mmui::RecyclerListView automationId=chat_message_list（虚拟化，OCR）
  输入框         Edit mmui::ChatInputField automationId=chat_input_field
中文输入必须走剪贴板粘贴（SendKeys 不支持 IME 字符）。
"""
from __future__ import annotations

import ctypes
import csv
import io
import logging
import os
import re
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass

logger = logging.getLogger("kindle-librarian.wx_uia")

MAIN_WINDOW = "mmui::MainWindow"
LOGIN_WINDOW = "mmui::LoginWindow"
DEFAULT_WX_EXE = r"C:\Program Files\Tencent\Weixin\Weixin.exe"
SW_RESTORE, SW_SHOW = 9, 5
SEARCH_FIELD = "mmui::XSearchField"
SEARCH_POPOVER = "mmui::SearchContentPopover"
EDIT_CLASS = "mmui::XValidatorTextEdit"
CHAT_PAGE = "mmui::ChatPage"
SESSION_LIST = "session_list"
MESSAGE_LIST = "chat_message_list"
INPUT_FIELD = "chat_input_field"
CHAT_NAME_LABEL = (
    "content_view.top_content_view.title_h_view.left_v_view."
    "left_content_v_view.left_ui_.big_title_line_h_view.current_chat_name_label"
)
SW_MAXIMIZE = 3

# 时间/日期类分隔行（OCR 把冒号识别成：或乱码、数字识成形近字母，用宽松规则）
_TIMESTAMP_RE = re.compile(
    r"^\d{1,2}[:：.].{0,6}$"                  # 22:39 / 22：3g（冒号后 OCR 噪声）
    r"|^\d{2}[^\d\s]{1,3}[\dA-Za-z].{0,3}$"   # 22还g（冒号被识成汉字/字母）
    r"|^(昨天|前天).*$"                                       # 昨天 10:20
    r"|^星期[一二三四五六日天].*$"
    r"|^周[一二三四五六日天].*$"
    r"|^\d{1,4}[-/年月]\d{1,2}([-/月]\d{0,2}日?)?"           # 2026-12-06 / 12月6日
    r"(\s+\d{1,2}[:：]\d{1,2})?.*$"
)
_CJK_RE = re.compile(r"[一-鿿㐀-䶿]")
_WORD_RE = re.compile(r"[\w一-鿿㐀-䶿]", re.UNICODE)


def has_word_chars(text: str) -> bool:
    """是否含字母/数字/CJK 实义字符（纯标点 OCR 碎片行过滤）。"""
    return bool(_WORD_RE.search(text or ""))


class WxUiaError(RuntimeError):
    """微信客户端不可达或控件结构变化"""


class WxLoggedOut(WxUiaError):
    """客户端在运行但未登录（出现登录窗），只能人工扫码，自动重试无法解决。"""


# ---- 进程/窗口生命周期（Win32，全部可在 WeChatClient 注入替换以便测试）----
def default_process_running(exe_name: str = "Weixin.exe") -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq %s" % exe_name,
             "/NH", "/FO", "CSV"],
            capture_output=True, timeout=10, text=True, errors="replace")
    except OSError:
        return False
    return exe_name.lower() in proc.stdout.lower()


def _weixin_pids(exe_name: str = "Weixin.exe") -> set[int]:
    try:
        proc = subprocess.run(
            ["tasklist", "/NH", "/FO", "CSV"],
            capture_output=True, timeout=10, text=True, errors="replace")
    except OSError:
        return set()
    pids: set[int] = set()
    for row in csv.reader(io.StringIO(proc.stdout)):
        if len(row) >= 2 and row[0].lower() == exe_name.lower():
            try:
                pids.add(int(row[1]))
            except ValueError:
                pass
    return pids


def default_restore_from_tray() -> bool:
    """枚举 Weixin 进程的顶级窗口，把 mmui::MainWindow 从托盘恢复。"""
    pids = _weixin_pids()
    if not pids:
        return False
    user32 = ctypes.windll.user32
    found: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                   wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, buf, 128)
            if buf.value == MAIN_WINDOW:
                found.append(int(hwnd))
        return True

    user32.EnumWindows(enum_proc(_cb), 0)
    if not found:
        return False
    hwnd = found[0]
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.SetForegroundWindow(hwnd)
    return True


def default_launch(exe_path: str) -> None:
    subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path),
                     close_fds=True)


@dataclass
class WxMessage:
    text: str
    is_self_side: bool          # 气泡位于聊天区右侧（自己发出的消息）
    class_name: str = "ocr"


def _is_cjk(ch: str) -> bool:
    return bool(_CJK_RE.match(ch))


def join_ocr_words(words: list[str]) -> str:
    """把一行 OCR 词拼回文本：CJK 相邻无空格，其余单空格，标点前不留空格。"""
    out = ""
    for token in words:
        if not out:
            out = token
            continue
        prev, cur = out[-1], token[0]
        if _is_cjk(prev) or _is_cjk(cur) or cur in "，。！？：；、）】」』.,!?%:;":
            out += token
        else:
            out += " " + token
    return re.sub(r"\s+", " ", out).strip()


def is_timestamp_line(text: str) -> bool:
    t = text.strip()
    if len(t) > 24:
        return False
    if _TIMESTAMP_RE.match(t):
        return True
    # 短行、两位数字开头且数字占比过半：OCR 噪声时间戳（如 22还g）；
    # 全数字短词（1984）不拦，避免误杀书名
    if len(t) <= 6 and re.match(r"^\d{2}", t) and not t.isdigit():
        digit_ratio = sum(ch.isdigit() for ch in t) / len(t)
        if digit_ratio >= 0.5:
            return True
    return False


def parse_ocr_tsv(tsv: str):
    """解析 ocr_capture.ps1 的 TSV（屏幕绝对坐标）→ [(x,y,w,h,text), ...]"""
    words = []
    for line in tsv.splitlines():
        parts = line.rstrip("\n").split("\t")
        if len(parts) != 5:
            continue
        try:
            x, y, w, h = (int(v) for v in parts[:4])
        except ValueError:
            continue
        text = parts[4].strip()
        if text:
            words.append((x, y, w, h, text))
    return words


def group_lines(words, y_tol: float = 8.0):
    """词按 y 聚类成行，返回 [{'y','items':[(x,y,w,h,t),...]}]，按 y 排序。"""
    lines: list[dict] = []
    for wd in sorted(words, key=lambda r: (r[1], r[0])):
        for ln in lines:
            if abs(ln["y"] - wd[1]) <= y_tol:
                ln["items"].append(wd)
                break
        else:
            lines.append({"y": wd[1], "items": [wd]})
    for ln in lines:
        ln["items"].sort(key=lambda r: r[0])
    lines.sort(key=lambda l: l["y"])
    return lines


def lines_to_messages(lines, region_left: int, region_right: int) -> list[WxMessage]:
    """行 → 消息：过滤时间戳，同行拼接，连续同侧且行间距小的多行合并为一条气泡。

    左右判定：行中心在消息区中线右侧 = 自己发出的气泡。
    """
    region_center = (region_left + region_right) / 2
    bubbles: list[dict] = []
    for ln in lines:
        items = ln["items"]
        text = join_ocr_words([it[4] for it in items])
        if not text or is_timestamp_line(text) or not has_word_chars(text):
            continue
        xs = [it[0] for it in items]
        xe = [it[0] + it[2] for it in items]
        line_center = (min(xs) + max(xe)) / 2
        is_self = line_center > region_center
        line_h = max(it[3] for it in items)
        bottom = ln["y"] + line_h
        # 与上一气泡同侧且垂直间距 <= 1.6 倍行高：同气泡换行，合并
        if bubbles and bubbles[-1]["is_self"] == is_self:
            gap = ln["y"] - bubbles[-1]["bottom"]
            if 0 <= gap <= line_h * 1.6:
                bubbles[-1]["parts"].append(text)
                bubbles[-1]["bottom"] = bottom
                continue
        bubbles.append({"is_self": is_self, "parts": [text], "bottom": bottom})
    return [WxMessage(text=join_ocr_words(b["parts"]),
                      is_self_side=b["is_self"]) for b in bubbles]


def _default_ocr_runner(rect) -> str:
    """调 ocr_capture.ps1 抓取指定屏幕矩形并 OCR，返回 TSV 字符串。"""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "ocr_capture.ps1")
    cmd = [
        "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", script,
        "-X", str(rect.left), "-Y", str(rect.top),
        "-W", str(rect.width()), "-H", str(rect.height()),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise WxUiaError("OCR 脚本启动失败: %r" % exc) from exc
    if proc.returncode != 0:
        raise WxUiaError("OCR 脚本失败 rc=%s: %s" %
                         (proc.returncode, (proc.stderr or "")[:200]))
    return proc.stdout


class WeChatClient:
    """uia 参数为 uiautomation 模块（生产）或 FakeUia（测试）。"""

    def __init__(self, uia, target_chat: str = "文件传输助手",
                 settle_seconds: float = 1.2, ocr_runner=None,
                 exe_path: str | None = None,
                 process_checker=None, launcher=None, tray_restorer=None):
        self.uia = uia
        self.target_chat = target_chat
        self.settle = settle_seconds
        self.ocr_runner = ocr_runner or _default_ocr_runner
        self.exe_path = exe_path or os.environ.get(
            "WX_EXE_PATH", DEFAULT_WX_EXE)
        self.process_checker = process_checker or default_process_running
        self.launcher = launcher or default_launch
        self.tray_restorer = tray_restorer or default_restore_from_tray
        self._current_chat = ""

    # ---- 生命周期：未运行 / 托盘 / 登出 三态自愈 ----
    def client_status(self) -> str:
        """ready=可操作；recoverable=主窗在但面板未渲染；tray=进程在窗隐藏；
        stopped=进程不在；logged_out=登录窗出现，需人工扫码。"""
        login = self.uia.WindowControl(ClassName=LOGIN_WINDOW, searchDepth=1)
        if login.Exists(2):
            return "logged_out"
        win = self.uia.WindowControl(ClassName=MAIN_WINDOW, searchDepth=1)
        if win.Exists(2):
            if win.ListControl(AutomationId=SESSION_LIST).Exists(2):
                return "ready"
            return "recoverable"
        if self.process_checker():
            return "tray"
        return "stopped"

    def ensure_client(self, wait_seconds: float = 90) -> None:
        """阻塞到客户端就绪；未运行自动拉起、托盘自动恢复；
        登出抛 WxLoggedOut（唯一需人工扫码的分支），超时抛 WxUiaError。"""
        deadline = time.time() + wait_seconds
        launched = False
        while time.time() < deadline:
            status = self.client_status()
            if status == "ready":
                return
            if status == "logged_out":
                raise WxLoggedOut(
                    "微信未登录：请在 PC 客户端扫码，bot 将自动继续")
            if status == "stopped":
                if not launched:
                    logger.info("微信未运行，拉起 %s", self.exe_path)
                    if not os.path.exists(self.exe_path):
                        raise WxUiaError(
                            "微信可执行文件不存在：%s（设 WX_EXE_PATH 修正）"
                            % self.exe_path)
                    self.launcher(self.exe_path)
                    launched = True
                time.sleep(2)
                continue
            if status == "tray":
                logger.info("微信在托盘，尝试恢复主窗口")
                self.tray_restorer()
                time.sleep(self.settle + 0.5)
                continue
            # recoverable：主窗在，强制宽窗 + 微信 Tab 唤醒面板
            win = self.uia.WindowControl(
                ClassName=MAIN_WINDOW, searchDepth=1)
            if win.Exists(2):
                self._ensure_wide(win)
                self._warm_up(win)
            time.sleep(1)
        raise WxUiaError("ensure_client %.0fs 内未就绪" % wait_seconds)

    # ---- 基础 ----
    def window(self):
        win = self.uia.WindowControl(ClassName=MAIN_WINDOW, searchDepth=1)
        if not win.Exists(6):
            raise WxUiaError("未找到微信主窗口（客户端未登录或被最小化到托盘）")
        return win

    def _paste(self, edit, text: str):
        edit.Click()
        self.uia.SetClipboardText(text)
        edit.SendKeys("{Ctrl}a", waitTime=0.05)
        edit.SendKeys("{Ctrl}v", waitTime=0.05)

    def _ensure_wide(self, win) -> None:
        """窄窗（手机模式）下会话/聊天面板结构不同，统一最大化到宽窗布局。"""
        rect = win.BoundingRectangle
        if rect.width() >= 1000:
            return
        hwnd = getattr(win, "NativeWindowHandle", 0)
        if hwnd:
            ctypes.windll.user32.ShowWindow(int(hwnd), SW_MAXIMIZE)
            time.sleep(self.settle)

    def _warm_up(self, win) -> None:
        """窄窗/恢复后主面板可能折叠未渲染，点「微信」Tab 强制恢复会话列表。"""
        session_list = win.ListControl(AutomationId=SESSION_LIST)
        if session_list.Exists(2):
            return
        tab = win.ButtonControl(ClassName="mmui::XTabBarItem", foundIndex=1)
        if tab.Exists(2):
            tab.Click()
            time.sleep(self.settle)

    def _open_from_session_list(self, win, name: str) -> bool:
        session_list = win.ListControl(AutomationId=SESSION_LIST)
        if not session_list.Exists(3):
            return False
        target_id = "session_item_%s" % name
        for item in session_list.GetChildren():
            if (item.AutomationId or "") == target_id:
                item.Click()
                time.sleep(self.settle)
                return True
        return False

    def _chat_open_verified(self, win, name: str) -> bool:
        label = win.TextControl(AutomationId=CHAT_NAME_LABEL)
        if label.Exists(2) and (label.Name or "").strip() == name:
            return win.ListControl(AutomationId=MESSAGE_LIST).Exists(2)
        # 标题锚点缺失时，消息区存在也视为成功（版本演化兜底）
        return win.ListControl(AutomationId=MESSAGE_LIST).Exists(2)

    # ---- 会话打开 ----
    def open_chat(self, name: str) -> None:
        """优先点会话列表项，不在列表时走搜索框通用路径。"""
        if self._current_chat == name:
            win = self.window()
            if self._chat_open_verified(win, name):
                return
            self._current_chat = ""  # 状态漂移，重新打开
        win = self.window()
        self._ensure_wide(win)
        self._warm_up(win)
        if self._open_from_session_list(win, name) and self._chat_open_verified(win, name):
            self._current_chat = name
            logger.info("从会话列表打开 %r", name)
            return
        # 第一次点击未验证成功时重试一次（窗口未前台/渲染延迟）
        if self._open_from_session_list(win, name) and self._chat_open_verified(win, name):
            self._current_chat = name
            logger.info("重试后从会话列表打开 %r", name)
            return

        search = win.GroupControl(ClassName=SEARCH_FIELD)
        if not search.Exists(5):
            raise WxUiaError("未找到搜索框 XSearchField，客户端界面可能已升级")
        search.Click()
        time.sleep(self.settle * 0.6)

        edit = win.EditControl(ClassName=EDIT_CLASS, foundIndex=1)
        if not edit.Exists(5):
            raise WxUiaError("未找到搜索输入框")
        self._paste(edit, name)
        time.sleep(self.settle * 1.5)

        popover = win.WindowControl(ClassName=SEARCH_POPOVER)
        if not popover.Exists(6):
            raise WxUiaError("搜索弹层未出现，关键词=%r" % name)
        result_list = popover.ListControl(AutomationId="search_list")
        if not result_list.Exists(5):
            raise WxUiaError("搜索弹层内无 search_list")

        target = None
        for item in result_list.GetChildren():
            item_name = (item.Name or "").strip()
            auto_id = item.AutomationId or ""
            # 优先精确联系人行（无 autoId），其次功能项
            if item_name == name and not auto_id:
                target = item
                break
            if auto_id == "search_item_function_%s" % name:
                target = item
        if target is None:
            raise WxUiaError("搜索结果未命中 %r" % name)
        target.Click()
        time.sleep(self.settle)
        if not self._chat_open_verified(win, name):
            raise WxUiaError("点击搜索结果后聊天页未打开 %r" % name)
        self._current_chat = name
        logger.info("已打开会话 %r", name)

    # ---- 消息读取（OCR）----
    def _message_list(self, win):
        ml = win.ListControl(AutomationId=MESSAGE_LIST)
        if not ml.Exists(4):
            raise WxUiaError(
                "未找到消息区 chat_message_list（会话未打开或界面已升级）")
        return ml

    def read_messages(self) -> list[WxMessage]:
        """OCR 读取当前聊天消息区的可见消息（仅屏幕可见部分）。

        抓屏为纯白（渲染器卡死/窗口被遮挡）时 OCR 零词，返回空列表并告警，
        由轮询层下一轮重试；不抛异常避免一次抖动杀死整个进程。
        """
        win = self.window()
        ml = self._message_list(win)
        rect = ml.BoundingRectangle
        tsv = self.ocr_runner(rect)
        words = parse_ocr_tsv(tsv)
        if not words:
            logger.warning("OCR 零结果，消息区可能被遮挡或渲染器异常，下轮重试")
            return []
        messages = lines_to_messages(group_lines(words), rect.left, rect.right)
        logger.debug("OCR 读到 %d 条可见消息", len(messages))
        return messages

    # ---- 发送 ----
    def _input_edit(self, win):
        """优先 4.x 专用 chat_input_field；缺失时回退最右 XValidatorTextEdit。"""
        dedicated = win.EditControl(AutomationId=INPUT_FIELD)
        if dedicated.Exists(3):
            return dedicated
        candidates = []
        idx = 1
        while idx <= 8:
            ed = win.EditControl(ClassName=EDIT_CLASS, foundIndex=idx)
            if not ed.Exists(1):
                break
            rect = ed.BoundingRectangle
            if rect.width() > 0:
                candidates.append((rect.left, ed))
            idx += 1
        if not candidates:
            raise WxUiaError("未找到消息输入框")
        candidates.sort()
        return candidates[-1][1]

    def send_text(self, text: str) -> None:
        win = self.window()
        edit = self._input_edit(win)
        self._paste(edit, text)
        time.sleep(0.2)
        edit.SendKeys("{Enter}", waitTime=0.1)
        time.sleep(0.4)
        logger.info("已发送消息: %r", text[:60])

    # ---- 校准工具 ----
    def dump_tree(self, max_depth: int = 7) -> str:
        """导出当前聊天页控件树，供登录后校准选择器。"""
        win = self.window()
        anchor = win.ListControl(AutomationId=MESSAGE_LIST)
        root = anchor if anchor.Exists(2) else win
        lines = []

        def walk(node, depth=0, budget=[300]):
            if depth > max_depth or budget[0] <= 0:
                return
            budget[0] -= 1
            lines.append("%s%s | name=%r | cls=%s | autoId=%s" % (
                "  " * depth, node.ControlTypeName,
                (node.Name or "")[:60], node.ClassName, node.AutomationId))
            for child in node.GetChildren():
                walk(child, depth + 1, budget)

        walk(root)
        return "\n".join(lines)
