"""心愿表：自驱轮「这一步要做什么」的跨轮状态。会话持有，游戏包提议与判定完成。"""

from dataclasses import dataclass


@dataclass
class Wish:
    """一条心愿。`key` 是游戏包给的稳定标识，用于去重、排序与完成判定。"""

    key: str
    kind: str
    text: str
    priority: int
    created: float
    expires: float
    note: str = ""

    def expired(self, now: float) -> bool:
        return now >= self.expires


class WishBoard:
    """心愿表：提议去重、挑当前最该做的一条、记下模型写下的打算。"""

    def __init__(self, limit: int = 8):
        self._limit = max(1, int(limit))
        self._items: list[Wish] = []

    def propose(self, key: str, kind: str, text: str, priority: int,
                ttl_s: float, now: float) -> Wish:
        """提议一条心愿；同 key 已存在就刷新文本、优先级与期限。"""
        for wish in self._items:
            if wish.key == key:
                wish.kind = str(kind)
                wish.text = str(text)
                wish.priority = int(priority)
                wish.expires = now + float(ttl_s)
                return wish
        wish = Wish(key=str(key), kind=str(kind), text=str(text), priority=int(priority),
                    created=now, expires=now + float(ttl_s))
        self._items.append(wish)
        self._items.sort(key=lambda item: (item.priority, item.created))
        del self._items[self._limit:]
        return wish

    def active(self, now: float) -> list[Wish]:
        """未过期的心愿；调用会顺手丢掉过期的。"""
        self._items = [wish for wish in self._items if not wish.expired(now)]
        return list(self._items)

    def pick(self, now: float) -> Wish | None:
        """当前该做的那条：优先级小的先，同级先来的先。"""
        active = self.active(now)
        return active[0] if active else None

    def has(self, key: str) -> bool:
        return any(wish.key == key for wish in self._items)

    def close(self, key: str) -> None:
        self._items = [wish for wish in self._items if wish.key != key]

    def note(self, key: str, text: str) -> None:
        """记下模型对这一条写下的打算，下一轮带出去。"""
        for wish in self._items:
            if wish.key == key:
                wish.note = str(text)
                return

    def clear(self) -> None:
        self._items = []

    def snapshot(self) -> list[dict]:
        return [
            {"key": wish.key, "kind": wish.kind, "text": wish.text,
             "priority": wish.priority, "note": wish.note}
            for wish in self._items
        ]