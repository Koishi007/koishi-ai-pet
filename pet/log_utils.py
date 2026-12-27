"""日志记录的 base64 截断，避免截图等二进制数据撑大日志。"""

from __future__ import annotations

import logging
import re

_BASE64_MIN_LEN = 256
_BASE64_KEEP_HEAD = 64
_BASE64_RE = re.compile(r"[A-Za-z0-9+/]{%d,}={0,2}" % _BASE64_MIN_LEN)
_INSTALLED = False


def truncate_base64(text: str) -> str:
    """截断文本中的长 base64 段，保留开头 64 字符。"""
    if not text or len(text) < _BASE64_MIN_LEN:
        return text

    def _replace(match: re.Match) -> str:
        raw = match.group(0)
        return f"{raw[:_BASE64_KEEP_HEAD]}…<base64 截断，原长 {len(raw)} 字符>"

    return _BASE64_RE.sub(_replace, text)


def install_base64_log_filter() -> None:
    """安装 LogRecordFactory，在日志记录生成时截断长 base64。"""
    global _INSTALLED
    if _INSTALLED:
        return
    original_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = original_factory(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:
            return record
        truncated = truncate_base64(message)
        if truncated != message:
            record.msg = truncated
            record.args = ()
        return record

    logging.setLogRecordFactory(factory)
    _INSTALLED = True
