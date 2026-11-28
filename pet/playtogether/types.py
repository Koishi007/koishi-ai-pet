"""输入类型表：投递档、登记机制与跨游戏通用的输入类型。

队列与循环只读登记里的声明，不按档名判断。游戏专属事件由各自子包在自己的
`register()` 里登记，系统包只放跨游戏通用的四种。
"""

from dataclasses import dataclass
from enum import Enum


class Joins(Enum):
    """输入随哪一次模型调用交出去。"""
    ANY_CALL = "any_call"   # 随下一次调用捎带
    OWN_CALL = "own_call"   # 只随自己引起的那次调用
    NONE = "none"           # 不是给模型的文本，不交给模型


def validate_delivery(wakes: bool, joins: Joins) -> None:
    """档位自检：会唤醒的档必须取得出，只随自己走的档必须叫得醒。"""
    if wakes and joins is Joins.NONE:
        raise ValueError("wakes=True 与 joins=NONE 冲突：会唤醒却取不出来")
    if joins is Joins.OWN_CALL and not wakes:
        raise ValueError("joins=OWN_CALL 与 wakes=False 冲突：只随自己那次走却叫不醒")


class Delivery(Enum):
    """投递档：`wakes` 是否参与熟度，`joins` 随哪次调用走。"""

    STEER = ("steer", True, Joins.ANY_CALL)
    FOLLOW_UP = ("follow_up", True, Joins.OWN_CALL)
    CONTROL = ("control", False, Joins.NONE)
    AMBIENT = ("ambient", False, Joins.ANY_CALL)
    NOTICE = ("notice", False, Joins.ANY_CALL)

    def __init__(self, label: str, wakes: bool, joins: Joins):
        self.label = label
        self.wakes = wakes
        self.joins = joins
        validate_delivery(wakes, joins)


@dataclass(frozen=True)
class InputType:
    """一条类型登记的完整声明。

    `always_urgent` 为真表示恒急，不看发送方；否则急与否由 `Inbox.push(urgent=...)` 决定。
    `cleared_by_interrupt` 为真表示切断时连队列里的同类条目一起清掉。
    `from_owner` 为真表示是玩家的话语，落库映射为 `user_msg`，否则映射为 `system_note`。
    `meta` 为真表示不落库。
    """
    type_id: str
    delivery: Delivery
    always_urgent: bool = False
    cleared_by_interrupt: bool = False
    from_owner: bool = False
    meta: bool = False
    owner: str = ""

    @property
    def event_type(self) -> str:
        """落库的事件 type；`meta` 的类型不落库。"""
        if self.meta:
            return ""
        return "user_msg" if self.from_owner else "system_note"


# 系统包内置四个通用类型，首次查表时构造
_SYSTEM_ROWS: tuple[tuple, ...] = (
    ("query", Delivery.STEER, True, True, True, False),
    ("end", Delivery.CONTROL, False, True, False, True),
    ("tick", Delivery.AMBIENT, False, False, False, False),
    ("task_done", Delivery.STEER, False, False, False, False),
)

_TABLE: dict[str, InputType] = {}


def _ensure_system_rows() -> None:
    if _TABLE:
        return
    for type_id, delivery, urgent, cleared, from_owner, meta in _SYSTEM_ROWS:
        _TABLE[type_id] = InputType(
            type_id=type_id, delivery=delivery, always_urgent=urgent,
            cleared_by_interrupt=cleared, from_owner=from_owner, meta=meta,
            owner="playtogether")


def register(type_id: str, delivery: Delivery, *, always_urgent: bool = False,
             cleared_by_interrupt: bool = False, from_owner: bool = False,
             meta: bool = False, owner: str = "") -> None:
    """登记一种输入类型。同一个 id 只能登记一次。"""
    _ensure_system_rows()
    if type_id in _TABLE:
        raise ValueError(f"输入类型已登记：{type_id}")
    _TABLE[type_id] = InputType(
        type_id=type_id, delivery=delivery, always_urgent=always_urgent,
        cleared_by_interrupt=cleared_by_interrupt, from_owner=from_owner,
        meta=meta, owner=owner)


def lookup(type_id: str) -> InputType:
    """按类型 id 查表；未登记的类型是编码错误。"""
    _ensure_system_rows()
    try:
        return _TABLE[type_id]
    except KeyError:
        raise KeyError(f"未登记的游戏会话输入类型：{type_id}") from None


def input_types() -> dict[str, InputType]:
    """整张类型表。"""
    _ensure_system_rows()
    return dict(_TABLE)


def waking_types() -> dict[str, InputType]:
    """参与熟度的类型。"""
    return {name: item for name, item in input_types().items() if item.delivery.wakes}


def clear_on_interrupt_types() -> tuple[str, ...]:
    """切断时清空的类型：声明了 `cleared_by_interrupt` 的行。"""
    return tuple(name for name, item in input_types().items() if item.cleared_by_interrupt)
