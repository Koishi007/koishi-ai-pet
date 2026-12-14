"""确认请求的数据结构：生产方填充展示字段，界面层只读字段渲染，不依赖 Qt。"""

import threading
import typing
from dataclasses import dataclass, field


@dataclass
class ConfirmRequest:
    """一条待确认请求：展示字段由生产方填充，主线程只写 result 并 set 事件。"""

    title: str = ""
    body: str = ""
    # body_html 非空时优先于 body 渲染，转义由生产方负责
    body_html: str = ""
    body_mono: bool = False
    meta: str = ""
    hint: str = ""
    # hint_level 与 level 取值：空串、warn、danger；前者定提示条配色，后者定卡片顶条配色
    hint_level: str = ""
    level: str = ""
    danger: bool = False
    allow_text: str = ""
    enter_allow: bool = False
    timeout_s: float = 0.0
    queue_grace_s: float = 0.0
    sequence: int = 0
    total: int = 0
    event: threading.Event = field(default_factory=threading.Event)
    shown: threading.Event = field(default_factory=threading.Event)
    shown_at: float = 0.0
    withdraw: typing.Callable[[], None] | None = None
    result: bool = False
