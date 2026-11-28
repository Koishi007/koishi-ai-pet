"""输入队列：条目、熟度与取件。

队列只当台账：不认识会话、不认识阶段、不认识停摆，只回答「现在熟没熟」并提供取件口。
能不能取由持有者判断。

「墙」是第一条控制条目的位置，没有则队尾。`ripeness`、`wants_answer`、`take_for_call`
三处都只看墙之前那一段、同一份声明，因此「熟了」与「取得到」是同一个判断的两个投影。
"""

import time
from dataclasses import dataclass

from pet.playtogether.types import Joins, lookup

DEFAULT_CAP = 200

LEVEL_MIN = 1
LEVEL_MAX = 10

# 最长等待按 60000 * level² / 3 毫秒计
_LONGEST_WAIT_S = 60.0 / 3.0


@dataclass(frozen=True)
class Entry:
    """一条输入。`urgent` 已合并类型表的恒急声明与发送方声明。"""
    seq: int
    type: str
    text: str
    ts: float
    urgent: bool

    @property
    def wakes(self) -> bool:
        return lookup(self.type).delivery.wakes


@dataclass(frozen=True)
class Ripeness:
    """熟度判定结果。"""
    ripe: bool
    urgent: bool
    reason: str


def clamp_level(level: int) -> int:
    return max(LEVEL_MIN, min(LEVEL_MAX, int(level)))


def longest_wait_s(level: int) -> float:
    """该档位下最老一条等待多久即开轮。"""
    return _LONGEST_WAIT_S * clamp_level(level) ** 2


class Inbox:
    """输入队列；不加锁，由持有者保证只在单一线程读写。"""

    def __init__(self, cap: int = DEFAULT_CAP):
        self._cap = max(1, int(cap))
        self._items: list[Entry] = []
        self._next_seq = 1
        self._dropped = 0
        self._dropped_unread = 0

    def __len__(self) -> int:
        return len(self._items)

    def push(self, type: str, text: str, ts: float | None = None,
             urgent: bool = False) -> Entry:
        """入队。恒急类型不看 `urgent`；超上限先丢最老的 `AMBIENT` 并记账。"""
        spec = lookup(type)
        entry = Entry(
            seq=self._next_seq,
            type=type,
            text=text,
            ts=time.monotonic() if ts is None else ts,
            urgent=bool(spec.always_urgent or urgent),
        )
        self._next_seq += 1
        self._items.append(entry)
        self._evict()
        return entry

    def _evict(self) -> None:
        while len(self._items) > self._cap:
            del self._items[self._evict_index()]
            self._dropped += 1
            self._dropped_unread += 1

    def _evict_index(self) -> int:
        """丢弃优先级：最老的捎带档，其次非控制条目，最后才动控制条目。"""
        for predicate in (
            lambda entry: not entry.wakes and lookup(entry.type).delivery.joins is not Joins.NONE,
            lambda entry: lookup(entry.type).delivery.joins is not Joins.NONE,
            lambda entry: True,
        ):
            for index, entry in enumerate(self._items):
                if predicate(entry):
                    return index
        return 0

    def _wall(self) -> int:
        for index, entry in enumerate(self._items):
            if lookup(entry.type).delivery.joins is Joins.NONE:
                return index
        return len(self._items)

    def ripeness(self, now: float, level: int) -> Ripeness:
        """该不该开一轮；只读状态，反复问答案一致。"""
        segment = self._items[:self._wall()]
        for entry in segment:
            if entry.urgent:
                return Ripeness(True, True, f"急件 {entry.type}")
        waking = [entry for entry in segment if entry.wakes]
        if not waking:
            return Ripeness(False, False, "无唤醒条目")
        level = clamp_level(level)
        if len(waking) >= level:
            return Ripeness(True, False, f"唤醒条目 {len(waking)} 条达到档位 {level}")
        waited = now - min(entry.ts for entry in waking)
        if waited >= longest_wait_s(level):
            return Ripeness(True, False, f"最老一条已等 {waited:.1f}s")
        return Ripeness(False, False, f"未熟：{len(waking)}/{level} 条，已等 {waited:.1f}s")

    def wants_answer(self) -> bool:
        """本来要停时还调不调：墙之前有没有唤醒条目。"""
        return any(entry.wakes for entry in self._items[:self._wall()])

    def take_for_call(self, answer_due: bool) -> list[Entry]:
        """按 `joins` 取件；只取墙之前那一段。

        `answer_due` 为真时这次调用本来就要回话，`OWN_CALL` 的条目随之交出。
        """
        wall = self._wall()
        taken: list[Entry] = []
        for entry in self._items[:wall]:
            joins = lookup(entry.type).delivery.joins
            if joins is Joins.ANY_CALL or (joins is Joins.OWN_CALL and answer_due):
                taken.append(entry)
        return self._remove(taken)

    def next_controls(self) -> list[Entry]:
        """墙上的控制条目；不出队，供循环判空。"""
        wall = self._wall()
        return [] if wall >= len(self._items) else [self._items[wall]]

    def take_controls(self) -> list[Entry]:
        """取走墙上的控制条目；它后面的等它执行完。"""
        return self._remove(self.next_controls())

    def clear_types(self, *types: str) -> int:
        """清掉指定类型的条目，返回清掉的条数。"""
        wanted = set(types)
        count = sum(1 for entry in self._items if entry.type in wanted)
        if count:
            self._items = [entry for entry in self._items if entry.type not in wanted]
        return count

    def clear_all(self) -> int:
        """清空队列，返回清掉的条数。"""
        count = len(self._items)
        self._items = []
        return count

    def dropped_count(self) -> int:
        """累计丢弃条数，供面板显示。"""
        return self._dropped

    def take_dropped_note(self) -> str | None:
        """取走未读的丢弃记账，返回给模型的一句提示；没有则返回 None。"""
        count, self._dropped_unread = self._dropped_unread, 0
        if count <= 0:
            return None
        return f"其间还有约 {count} 件事没有记下"

    def snapshot(self) -> dict:
        """面板用的只读快照。"""
        wall = self._wall()
        return {
            "size": len(self._items),
            "waking": sum(1 for entry in self._items[:wall] if entry.wakes),
            "urgent": any(entry.urgent for entry in self._items[:wall]),
            "dropped": self._dropped,
        }

    def _remove(self, entries: list[Entry]) -> list[Entry]:
        if not entries:
            return []
        seqs = {entry.seq for entry in entries}
        self._items = [entry for entry in self._items if entry.seq not in seqs]
        return entries
