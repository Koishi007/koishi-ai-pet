"""Minecraft 子包：工具载体、start/stop 方法、终端命令与本游戏输入类型的登记。

`register()` 在装配时调用，不依赖桥连接。桥上报的 op 在 `ready` 之后由
`pet/playtogether/op_tools.py` 动态注册成工具方法。
"""

import logging

from pet.playtogether.games import register_game, start_game, stop_game
from pet.playtogether.types import Delivery, register as register_type
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"
GAME_ID = "minecraft"

# 游戏专属输入类型：名字是 Minecraft 的概念，换一款游戏由那款游戏的子包登记
_GAME_TYPES = (
    ("chat", Delivery.STEER, False),
    ("chat overheard", Delivery.AMBIENT, False),
    ("hurt", Delivery.STEER, True),
    ("targeted", Delivery.STEER, True),
    ("death", Delivery.STEER, True),
    ("respawn", Delivery.STEER, True),
    ("inventory", Delivery.AMBIENT, False),
    ("advancement", Delivery.AMBIENT, False),
)

_COMMAND_SCHEMA = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
    },
}


def register(registry=None) -> None:
    """登记工具载体、命令、输入类型与托盘菜单项。重复调用无副作用。"""
    registry = registry or TOOL_REGISTRY
    _register_types()
    register_game(GAME_ID, "Minecraft", panel_factory=_make_panel)
    if registry.get_tool(TOOL_NAME) is not None:
        return
    _register_tool(registry)


def _make_panel():
    """面板延迟创建：本模块零 Qt，面板在用到时才导入。"""
    from pet.playtogether.minecraft.panel import MinecraftPanel

    return MinecraftPanel()


def _register_types() -> None:
    for type_id, delivery, urgent in _GAME_TYPES:
        try:
            register_type(type_id, delivery, always_urgent=urgent, owner=GAME_ID)
        except ValueError:
            continue  # 已登记过


def _register_tool(registry) -> None:
    """`meta=True` 让工具不进右键菜单与 tool_search 管理列表。

    游戏会话不是「勾选即启用」的能力，要先连桥、填地址、点开始。
    """
    registry.register(
        TOOL_NAME,
        "Minecraft 实时陪玩：连上服务器后由游戏会话驱动，不按单次调用使用",
        group=TOOL_NAME, meta=True, side_effect=True, serial=True)

    output = ToolOutputDefinition(schema=_COMMAND_SCHEMA)
    registry.add_method(
        TOOL_NAME, "start", "开始陪玩会话：检查开关后拉起控制桥",
        handler=_start, output=output, timeout=45.0)
    registry.add_method(
        TOOL_NAME, "stop", "结束陪玩会话：投递 end 控制条目",
        handler=_stop, output=output, timeout=15.0)

    registry.add_command(
        TOOL_NAME, name="minecraft",
        rows=(("start", "开始陪玩会话"), ("stop", "结束陪玩会话")),
        resolve=_resolve,
        words=("start", "stop"),
        flags=(),
        examples=(":minecraft start", ":minecraft stop"))


def _resolve(arg: str):
    action = (arg or "").strip().lower()
    if action in ("start", ""):
        return "start", {}
    if action == "stop":
        return "stop", {}
    raise ValueError("用法：:minecraft start|stop")


def _start():
    return start_game(GAME_ID)


def _stop():
    return stop_game(GAME_ID)
