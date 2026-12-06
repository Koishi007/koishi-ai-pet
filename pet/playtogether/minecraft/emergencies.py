"""Minecraft 的紧急事项：生存危机提议、解除判定与注入正文。"""

from dataclasses import dataclass

from pet.playtogether.minecraft.minecraft_prompt import emergency_text

# 表的上限：同时存在的危机不会多到这个数，超出按优先级截断
_LIMIT = 8


def _drowning(danger: dict) -> bool:
    """氧气读数有效且不足 6 时算溺水。"""
    oxygen = danger.get("oxygen")
    return bool(danger.get("inWater")) and oxygen is not None and oxygen <= 6


def _proposals(rhythm: dict) -> list[dict]:
    """按当前状态列出生存危机；文案放 text_key 与 params，同一 key 由表去重。"""
    danger = rhythm.get("danger") or {}
    health = rhythm.get("health")
    food = rhythm.get("food")
    items = []
    if danger.get("inLava") or _drowning(danger):
        items.append({"key": "escape", "text_key": "escape", "params": {},
                      "priority": 0, "ttl_s": 120})
    if health is not None and health <= 8:
        close = [item for item in danger.get("hostiles") or []
                 if (item.get("distance") or 0) <= 8]
        if close:
            items.append({"key": "heal", "text_key": "heal_near",
                          "params": {"hostile": close[0].get("name") or "怪物"},
                          "priority": 1, "ttl_s": 180})
        else:
            items.append({"key": "heal", "text_key": "heal_quiet", "params": {},
                          "priority": 1, "ttl_s": 180})
    elif food is not None and food <= 8:
        items.append({"key": "feed", "text_key": "feed", "params": {},
                      "priority": 2, "ttl_s": 240})
    items.sort(key=lambda item: item["priority"])
    return items


def _cleared(key: str, rhythm: dict) -> bool:
    """这条危机是否已经解除。"""
    danger = rhythm.get("danger") or {}
    if key == "escape":
        return not danger.get("inLava") and not _drowning(danger)
    if key == "heal":
        return (rhythm.get("health") or 0) >= 14
    if key == "feed":
        return (rhythm.get("food") or 0) >= 14
    return False


@dataclass
class _Emergency:
    """一条危机。`key` 决定解除判定，`text` 是给模型看的一句话。"""

    key: str
    text: str
    priority: int
    created: float
    expires: float

    def expired(self, now: float) -> bool:
        return now >= self.expires


class EmergencyBoard:
    """生存危机表：提议去重、按优先级排；解除与过期时把正文交回调用方。

    生命周期跟着适配器：`adapter_factory()` 每局新建适配器，表随之清空。
    """

    def __init__(self, limit: int = _LIMIT):
        self._limit = max(1, int(limit))
        self._items: list[_Emergency] = []

    def refresh(self, rhythm: dict, now: float) -> list[str]:
        """并入本轮提议、去掉已解除与过期的，返回去掉那些的正文。"""
        gone = {item.key: item.text for item in self._items}
        for item in _proposals(rhythm):
            key = str(item["key"])
            text = emergency_text(str(item.get("text_key") or ""), item.get("params"))
            self._propose(key, text, int(item.get("priority", 5)),
                          float(item.get("ttl_s", 300)), now)
            gone[key] = text
        kept = []
        for item in self._items:
            if item.expired(now) or _cleared(item.key, rhythm):
                gone.setdefault(item.key, item.text)
            else:
                kept.append(item)
        self._items = kept
        alive = {item.key for item in kept}
        return [text for key, text in gone.items() if key not in alive]

    def text(self) -> str:
        """优先级最小的一条正文；没有返回空串。"""
        items = self._items
        return items[0].text if items else ""

    def _propose(self, key: str, text: str, priority: int, ttl_s: float,
                 now: float) -> None:
        """同 key 已存在就刷新文本与期限，否则新建。"""
        item = next((row for row in self._items if row.key == key), None)
        if item is None:
            item = _Emergency(key=key, text=text, priority=priority,
                              created=now, expires=now + ttl_s)
            self._items.append(item)
        else:
            item.text = text
            item.priority = priority
            item.expires = now + ttl_s
        self._items.sort(key=lambda row: (row.priority, row.created))
        del self._items[self._limit:]
