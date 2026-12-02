"""输入类型表：投递档、登记机制与跨游戏通用的输入类型。"""

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from pet.playtogether.playtogether_prompts import system_hint


class Joins(Enum):
    """输入随哪一次模型调用交出去。"""
    ANY_CALL = "any_call"   # 随下一次调用捎带
    OWN_CALL = "own_call"   # 只随自己引起的那次调用
    NONE = "none"           # 不是给模型的文本，不交给模型


def validate_delivery(wakes: bool, joins: Joins, escalates: bool = False) -> None:
    """档位自检：会唤醒的档必须取得出，只随自己走的档必须叫得醒，可升格的档必须是不唤醒的捎带档。"""
    if wakes and joins is Joins.NONE:
        raise ValueError("wakes=True 与 joins=NONE 冲突：会唤醒却取不出来")
    if joins is Joins.OWN_CALL and not wakes:
        raise ValueError("joins=OWN_CALL 与 wakes=False 冲突：只随自己那次走却叫不醒")
    if escalates and (wakes or joins is not Joins.ANY_CALL):
        raise ValueError("escalates=True 只能落在不唤醒的捎带档：升格后按插话办")


# 开轮优先级：事件先于自驱。两者都是急件，但自驱只在没有事件急件时开轮
PRIORITY_EVENT = 0
PRIORITY_SELF = 1


class Delivery(Enum):
    """投递档：`wakes` 能否成为急件，`joins` 随哪次调用走，`escalates` 能否被发送方标急升格。"""

    STEER = ("steer", True, Joins.ANY_CALL, False)
    FOLLOW_UP = ("follow_up", True, Joins.OWN_CALL, False)
    CONTROL = ("control", False, Joins.NONE, False)
    AMBIENT = ("ambient", False, Joins.ANY_CALL, False)
    NOTICE = ("notice", False, Joins.ANY_CALL, True)

    def __init__(self, label: str, wakes: bool, joins: Joins, escalates: bool = False):
        self.label = label
        self.wakes = wakes
        self.joins = joins
        self.escalates = escalates
        validate_delivery(wakes, joins, escalates)


@dataclass(frozen=True)
class InputType:
    """一条类型登记的完整声明；控制档条目由 handler 执行，其余档位交给模型。"""
    type_id: str
    delivery: Delivery
    always_urgent: bool = False         # 恒急，不看发送方
    from_owner: bool = False            # 玩家话语，落库为 user_msg
    ephemeral: bool = False             # 只活在这一轮：不落库，历史里不重现
    interrupts: bool = False            # 到达时打断正在进行的游戏动作
    handler: Callable | None = None     # 控制条目的执行函数，入参是会话
    owner: str = ""
    priority: int = PRIORITY_EVENT      # 开轮优先级，事件 0 先于自驱 1
    completion: bool = False            # 异步完成回执，落库为 tool_result
    label: str = ""                     # user 段里的分块标题；空表示不交给模型
    hint: str = ""                      # 这类输入到达时该怎么做，写在分块末尾
    log_title: str = ""                 # 运行记录里的标题；空则用 label

    @property
    def log_name(self) -> str:
        """运行记录用的标题：优先中性版，没有才退回 label。"""
        return self.log_title or self.label

    def __post_init__(self):
        if (self.delivery is Delivery.CONTROL) != (self.handler is not None):
            raise ValueError(
                f"输入类型 {self.type_id}：控制档必须登记 handler，其余档位不得登记")
        if self.always_urgent and not self.delivery.wakes:
            raise ValueError(
                f"输入类型 {self.type_id}：不唤醒的档不能恒急，需要险情唤醒就用 NOTICE 升格")
        if self.priority not in (PRIORITY_EVENT, PRIORITY_SELF):
            raise ValueError(
                f"输入类型 {self.type_id}：优先级只有 {PRIORITY_EVENT}（事件）与 "
                f"{PRIORITY_SELF}（自驱）两档")

    def effective_urgent(self, as_sent: bool) -> bool:
        """条目生效后急不急；旁听与控制条目发送方怎么标都不急。"""
        if not (self.delivery.wakes or self.delivery.escalates):
            return False
        return bool(self.always_urgent or as_sent)

    @property
    def event_type(self) -> str:
        """落库的事件 type；`ephemeral` 的类型返回空串，不落库。"""
        if self.ephemeral:
            return ""
        if self.completion:
            return "tool_result"
        return "user_msg" if self.from_owner else "system_note"

def _end_session(session) -> None:
    session.end(reason="user")


# 系统包内置五个通用类型，首次查表时构造；文案在 playtogether_prompts 的 SYSTEM_HINTS
# 每行：类型、投递档、恒急、玩家话语、不落库、打断、handler、优先级、完成回执、日志标题
_SYSTEM_ROWS: tuple[tuple, ...] = (
    ("query", Delivery.STEER, True, True, False, False, None, PRIORITY_EVENT, False,
     "玩家发言"),
    ("end", Delivery.CONTROL, False, False, True, False, _end_session, PRIORITY_EVENT, False,
     "结束会话"),
    # 提醒只在当轮捎带，进历史会变成过期噪声
    ("tick", Delivery.AMBIENT, False, False, True, False, None, PRIORITY_EVENT, False,
     "提醒"),
    # 动作完成是继续决策的时机：恒急，否则要等满最长等待才开下一轮
    ("task_done", Delivery.STEER, True, False, False, False, None, PRIORITY_EVENT, True,
     "动作完成"),
    # 自驱轮自己说的话已经落成 assistant_turn，再记一条「我开了一轮」是重复记账
    ("self_start", Delivery.STEER, True, False, True, False, None, PRIORITY_SELF, False,
     "自驱"),
)

_TABLE: dict[str, InputType] = {}


def _ensure_system_rows() -> None:
    if _TABLE:
        return
    for (type_id, delivery, urgent, from_owner, ephemeral, interrupts, handler, priority,
         completion, log_title) in _SYSTEM_ROWS:
        label, hint = system_hint(type_id)
        _TABLE[type_id] = InputType(
            type_id=type_id, delivery=delivery, always_urgent=urgent,
            from_owner=from_owner, ephemeral=ephemeral, interrupts=interrupts, handler=handler,
            owner="playtogether", priority=priority, completion=completion,
            label=label, hint=hint, log_title=log_title)


def register(type_id: str, delivery: Delivery, *, always_urgent: bool = False,
             from_owner: bool = False, ephemeral: bool = False, interrupts: bool = False,
             handler: Callable | None = None, owner: str = "",
             priority: int = PRIORITY_EVENT, completion: bool = False,
             label: str = "", hint: str = "", log_title: str = "") -> None:
    """登记一种输入类型。同一个 id 只能登记一次。

    `label` / `hint` 给模型看，可以带人称；`log_title` 给运行记录看，用客观说法。
    """
    _ensure_system_rows()
    if type_id in _TABLE:
        raise ValueError(f"输入类型已登记：{type_id}")
    _TABLE[type_id] = InputType(
        type_id=type_id, delivery=delivery, always_urgent=always_urgent,
        from_owner=from_owner, ephemeral=ephemeral, interrupts=interrupts,
        handler=handler, owner=owner, priority=priority, completion=completion,
        label=label, hint=hint, log_title=log_title)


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
    """能唤醒的类型。"""
    return {name: item for name, item in input_types().items() if item.delivery.wakes}


def interrupt_types() -> frozenset[str]:
    """到达时打断正在进行动作的类型。"""
    return frozenset(name for name, item in input_types().items() if item.interrupts)
