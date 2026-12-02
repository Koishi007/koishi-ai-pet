"""会话的活动记录：给人看的调试流水，不是原始日志。

只记"发生了什么"，不记堆栈、路径与字段名。环形缓冲固定在内存里，退出即清。
"""

import threading
import time

# 缓冲条数；面板只显示最近这些，早期的丢弃
ACTIVITY_LIMIT = 200

# 分类：决定面板里的颜色与筛选
KIND_CONNECT = "connect"
KIND_MODEL = "model"
KIND_TOOL = "tool"
KIND_EVENT = "event"
KIND_ERROR = "error"


class ActivityLog:
    """环形缓冲的活动流水；多线程写入，读侧拿快照。"""

    def __init__(self, limit: int = ACTIVITY_LIMIT):
        self._limit = limit
        self._rows: list[dict] = []
        self._lock = threading.Lock()
        self._clock = time.time

    def add(self, kind: str, text: str) -> None:
        """记一条；空白文本忽略。"""
        body = (text or "").strip()
        if not body:
            return
        row = {"ts": self._clock(), "kind": kind, "text": body}
        with self._lock:
            self._rows.append(row)
            if len(self._rows) > self._limit:
                del self._rows[: len(self._rows) - self._limit]

    def rows(self) -> list[dict]:
        """当前快照，按时间升序。"""
        with self._lock:
            return list(self._rows)

    def clear(self) -> None:
        with self._lock:
            self._rows.clear()

    def count(self) -> int:
        """当前条数；面板用它判断有没有新内容。"""
        with self._lock:
            return len(self._rows)


# 每类前的符号，纯文本控件里用字符区分类型
KIND_MARK = {
    KIND_CONNECT: "◆",
    KIND_MODEL: "◇",
    KIND_TOOL: "›",
    KIND_EVENT: "·",
    KIND_ERROR: "!",
}


def format_rows(rows: list[dict]) -> list[str]:
    """逐行显示文本；同一秒内只在第一条上带时间，其余留空对齐。"""
    out: list[str] = []
    last_stamp = ""
    for row in rows:
        stamp = time.strftime("%H:%M:%S", time.localtime(row.get("ts", 0)))
        mark = KIND_MARK.get(row.get("kind", ""), " ")
        text = row.get("text", "")
        head = f"{stamp} {mark}" if stamp != last_stamp else f"{' ' * len(stamp)} {mark}"
        out.append(f"{head} {text}")
        last_stamp = stamp
    return out
