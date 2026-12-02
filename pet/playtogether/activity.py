"""会话的活动记录"""

import time

# 缓冲条数；面板只显示最近这些，早期的丢弃
ACTIVITY_LIMIT = 200

# 分类：决定行首符号
KIND_CONNECT = "connect"
KIND_MODEL = "model"
KIND_TOOL = "tool"
KIND_EVENT = "event"


class ActivityLog:
    """环形缓冲的活动流水。"""

    def __init__(self, limit: int = ACTIVITY_LIMIT):
        self._limit = limit
        self._rows: list[dict] = []
        self._version = 0
        self._clock = time.time

    @property
    def version(self) -> int:
        """内容版本号：`add` 与 `clear` 都递增，跨清空单调，读侧按它判断要不要重绘。"""
        return self._version

    def add(self, kind: str, text: str) -> None:
        """记一条；空白文本忽略。"""
        body = (text or "").strip()
        if not body:
            return
        self._rows.append({"ts": self._clock(), "kind": kind, "text": body})
        if len(self._rows) > self._limit:
            del self._rows[: len(self._rows) - self._limit]
        self._version += 1

    def rows(self) -> list[dict]:
        """当前快照，按时间升序。"""
        return list(self._rows)

    def clear(self) -> None:
        self._rows.clear()
        self._version += 1


# 每类前的符号，纯文本控件里用字符区分类型
KIND_MARK = {
    KIND_CONNECT: "◆",
    KIND_MODEL: "◇",
    KIND_TOOL: "›",
    KIND_EVENT: "·",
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
