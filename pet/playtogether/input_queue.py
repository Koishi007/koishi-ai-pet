"""输入队列：条目、急件与取件。队列只回答「有没有急件」并提供取件口，能不能取由持有者判断。"""

import time
from dataclasses import dataclass

from pet.playtogether.input_types import PRIORITY_EVENT, Joins, lookup

DEFAULT_CAP = 200


@dataclass(frozen=True)
class Entry:
    """一条输入。`urgent` 已合并类型表的恒急声明与发送方声明；`images` 只在内存里带。"""
    seq: int
    type: str
    text: str
    ts: float
    urgent: bool
    images: tuple = ()

    @property
    def wakes(self) -> bool:
        return lookup(self.type).delivery.wakes

    @property
    def priority(self) -> int:
        return lookup(self.type).priority


class InputQueue:
    """输入队列；不加锁，由持有者保证只在单一线程读写。"""

    def __init__(self, cap: int = DEFAULT_CAP):
        self._cap = max(1, int(cap))
        self._items: list[Entry] = []
        self._next_seq = 1
        self._dropped = 0
        self._dropped_unread = 0
        self._evicted: list[int] = []

    def __len__(self) -> int:
        return len(self._items)

    def push(self, type: str, text: str, ts: float | None = None,
             urgent: bool = False, images: tuple = ()) -> Entry:
        """入队。恒急类型不看 `urgent`；超上限先丢最老的 `AMBIENT` 并记账。"""
        spec = lookup(type)
        entry = Entry(
            seq=self._next_seq,
            type=type,
            text=text,
            ts=time.monotonic() if ts is None else ts,
            urgent=spec.effective_urgent(urgent),
            images=tuple(images),
        )
        self._next_seq += 1
        self._items.append(entry)
        self._evict()
        return entry

    def _evict(self) -> None:
        while len(self._items) > self._cap:
            index = self._evict_index()
            self._evicted.append(self._items[index].seq)
            del self._items[index]
            self._dropped += 1
            self._dropped_unread += 1

    def take_evicted(self) -> list[int]:
        """取走被丢弃条目的序号，供持有者清理按序号记的映射。"""
        seqs, self._evicted = self._evicted, []
        return seqs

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

    def urgent_pending(self, priority: int | None = None) -> bool:
        """墙之前有没有急件；给了 `priority` 就只看那一档。"""
        return any(
            entry.urgent and (priority is None or entry.priority == priority)
            for entry in self._items[:self._wall()])

    def urgent_types(self) -> frozenset[str]:
        """墙之前急件的类型集合，供持有者判断这批急件要不要错开。"""
        return frozenset(
            entry.type for entry in self._items[:self._wall()] if entry.urgent)

    def wants_answer(self) -> bool:
        """本来要停时还调不调：墙之前有没有唤醒条目。"""
        return any(entry.wakes for entry in self._items[:self._wall()])

    def take_for_call(self, answer_due: bool) -> list[Entry]:
        """按 `joins` 取件；只取墙之前那一段。"""
        wall = self._wall()
        taken: list[Entry] = []
        for entry in self._items[:wall]:
            joins = lookup(entry.type).delivery.joins
            if joins is Joins.ANY_CALL or (joins is Joins.OWN_CALL and answer_due):
                taken.append(entry)
        return self._remove(taken)

    def take_steer(self) -> list[Entry]:
        """取走墙之前的事件急件，供在途那一轮插话；自驱条目不算。"""
        wall = self._wall()
        taken = [entry for entry in self._items[:wall]
                 if entry.urgent and entry.priority == PRIORITY_EVENT
                 and lookup(entry.type).delivery.joins is Joins.ANY_CALL]
        return self._remove(taken)

    def restore(self, entries: list[Entry]) -> None:
        """把没被取走的条目放回队列；按序号重排。"""
        if not entries:
            return
        self._items.extend(entries)
        self._items.sort(key=lambda entry: entry.seq)
        self._evict()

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
        kept = [entry for entry in self._items if entry.type not in wanted]
        count = len(self._items) - len(kept)
        if count:
            self._evicted.extend(entry.seq for entry in self._items if entry.type in wanted)
            self._items = kept
        return count

    def clear_all(self) -> int:
        """清空队列，返回清掉的条数。"""
        count = len(self._items)
        self._evicted.extend(entry.seq for entry in self._items)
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
