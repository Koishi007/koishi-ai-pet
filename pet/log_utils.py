"""日志记录的 base64 截断，避免截图等二进制数据撑大日志。"""

from __future__ import annotations

import logging
import re

_BASE64_MIN_LEN = 256
_BASE64_KEEP_HEAD = 64
_BASE64_PAYLOAD = r"[A-Za-z0-9+/]{%d,}={0,2}" % _BASE64_MIN_LEN
_DATA_URI_RE = re.compile(
    r"(?P<prefix>data:[^;\s\"']+;base64,)(?P<payload>" + _BASE64_PAYLOAD + r")"
)
_FIELD_RE = re.compile(
    r"(?ix)"
    r"(?P<prefix>"
    r"(?:[\"'](?:base64|b64_json|image_base64|data_base64|data)[\"']\s*[:=]\s*[\"']?"
    r"|\b(?:base64|b64_json|image_base64|data_base64)\b\s*[:=]\s*[\"']?)"
    r")"
    r"(?P<payload>" + _BASE64_PAYLOAD + r")"
)


def _replace_payload(match: re.Match) -> str:
    payload = match.group("payload")
    return (f"{match.group('prefix')}{payload[:_BASE64_KEEP_HEAD]}"
            f"…<base64 截断，原长 {len(payload)} 字符>")


def truncate_base64(text: str) -> str:
    """截断数据 URI 或 base64 字段中的长负载，保留开头 64 字符。"""
    if not text or len(text) < _BASE64_MIN_LEN:
        return text
    text = _DATA_URI_RE.sub(_replace_payload, text)
    return _FIELD_RE.sub(_replace_payload, text)


class Base64TruncatingFormatter(logging.Formatter):
    """在最终格式化文本上截断 base64，包含异常堆栈。"""

    def format(self, record: logging.LogRecord) -> str:
        return truncate_base64(super().format(record))
