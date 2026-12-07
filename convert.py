# -*- coding: utf-8 -*-
"""格式转换模块：封装 Calibre ebook-convert（epub -> mobi）。

runner 可注入：单测传 fake runner 即可零依赖验证参数拼装与错误分支；
生产默认 subprocess.run 调本机真实 Calibre。
"""
from __future__ import annotations

import os
import subprocess


class ConvertError(RuntimeError):
    """格式转换失败"""


def convert_to_mobi(epub_path: str, out_path: str | None = None,
                    binary: str = "", runner=subprocess.run,
                    timeout: int = 180) -> str:
    """把 epub 转成 mobi，返回输出文件路径。

    Args:
        epub_path: 输入 epub
        out_path:  输出 mobi 路径，None 时同目录同名 .mobi
        binary:    ebook-convert 可执行文件路径，空串则用 PATH 中的命令
        runner:    可调用对象，签名兼容 subprocess.run，便于 mock
    """
    if not os.path.exists(epub_path):
        raise ConvertError("输入文件不存在: %s" % epub_path)

    if out_path is None:
        out_path = os.path.splitext(epub_path)[0] + ".mobi"

    # Calibre 9.x 已移除 --mobilize；输出格式由 out_path 扩展名推断
    cmd = [binary or "ebook-convert", epub_path, out_path]
    try:
        result = runner(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ConvertError("转换超时（>%ss）: %s" % (timeout, epub_path)) from exc
    except OSError as exc:
        raise ConvertError("无法启动 ebook-convert（Calibre 未安装？）: %r" % exc) from exc

    returncode = getattr(result, "returncode", 1)
    if returncode != 0 or not os.path.exists(out_path):
        stderr = getattr(result, "stderr", "") or ""
        raise ConvertError("ebook-convert 失败 rc=%s: %s" % (returncode, stderr.strip()))
    if os.path.getsize(out_path) == 0:
        raise ConvertError("转换产物为空: %s" % out_path)
    return out_path
