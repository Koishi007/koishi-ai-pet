"""Minecraft 子包：工具载体、start/stop 方法、终端命令与本游戏输入类型的登记。"""

import logging

from pet.playtogether.catalog import register_playtogether
from pet.playtogether.launcher import start_playtogether, stop_playtogether
from pet.playtogether.input_types import Delivery, register as register_type
from pet.playtogether.minecraft import places
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"
PLAYTOGETHER_ID = "minecraft"

NODE_PACKAGES = ("ws", "mineflayer", "mineflayer-pathfinder",
                 "mineflayer-collectblock", "mineflayer-auto-eat",
                 "mineflayer-armor-manager", "mineflayer-tool",
                 "mineflayer-bloodhound", "mineflayer-totem-auto",
                 "@nxg-org/mineflayer-auto-buff", "@nxg-org/mineflayer-smooth-look",
                 "mineflayer-mouse", "prismarine-recipe", "vec3")
PYTHON_MODULES = ("websockets",)

# 游戏专属输入类型：名字是 Minecraft 的概念，换一款游戏由那款游戏的子包登记
# 第三列是「恒急」，第四列是「到达即打断正在进行的动作」：主人说话与挨打必须让身体先停下，
# 否则指令说了、模型答应了，游戏里的长动作还在跑
_PLAYTOGETHER_EVENT_TYPES = (
    ("chat", Delivery.STEER, True, True),
    ("chat overheard", Delivery.AMBIENT, False, False),
    ("hurt", Delivery.STEER, True, True),
    ("targeted", Delivery.STEER, True, True),
    ("death", Delivery.STEER, True, False),
    ("respawn", Delivery.STEER, True, False),
    ("inventory", Delivery.AMBIENT, False, False),
    ("advancement", Delivery.AMBIENT, False, False),
    # 本地反应层自己处置过的险情：常态只告知，险情由桥标 urgent 升格
    ("reaction", Delivery.NOTICE, False, False),
    # 伤害来源推断：比「掉血了」多一个「谁打的」，供模型判断要不要还手
    ("hurt_source", Delivery.AMBIENT, False, False),
    # 昼夜切换：只在白天与夜晚交替时报一次
    ("daytime", Delivery.AMBIENT, False, False),
    # 主人走近：在范围外待够时间后走进 4 格才报，判定在桥侧，非主人由 hear_filter 丢掉
    ("player_near", Delivery.STEER, True, False),
    # 主人被打：附近玩家受伤单独报，非主人由 hear_filter 丢掉
    ("owner_hurt", Delivery.STEER, True, False),
    # 桥自身的接入故障：插件没加载上、握手失败这类，模型要知道哪项能力缺了
    ("bridge_error", Delivery.NOTICE, False, False),
    # 不死图腾被消耗：血刚见过底，模型要立刻知道
    ("totem_pop", Delivery.STEER, True, False),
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
    register_playtogether(PLAYTOGETHER_ID, "Minecraft", panel_factory=_make_panel,
                  node_packages=NODE_PACKAGES, python_modules=PYTHON_MODULES)
    if registry.get_tool(TOOL_NAME) is not None:
        return
    _register_tool(registry)


def _make_panel():
    """面板延迟创建：本模块零 Qt，面板在用到时才导入。"""
    from pet.playtogether.minecraft.panel import MinecraftPanel

    return MinecraftPanel()


def _register_types() -> None:
    for type_id, delivery, urgent, interrupts in _PLAYTOGETHER_EVENT_TYPES:
        try:
            register_type(type_id, delivery, always_urgent=urgent,
                          interrupts=interrupts, owner=PLAYTOGETHER_ID)
        except ValueError:
            continue  # 已登记过


def _register_tool(registry) -> None:
    """`meta=True` 让工具不进右键菜单与 tool_search 管理列表；这类工具要先连桥、填地址、点开始才能用。"""
    registry.register(
        TOOL_NAME,
        "Minecraft 一起玩：连上服务器后由游戏会话驱动，不按单次调用使用",
        group=TOOL_NAME, meta=True, side_effect=True, serial=True)

    output = ToolOutputDefinition(schema=_COMMAND_SCHEMA)
    registry.add_method(
        TOOL_NAME, "start", "开始会话：检查开关后拉起控制桥",
        handler=_start, output=output, timeout=45.0)
    registry.add_method(
        TOOL_NAME, "stop", "结束会话：投递 end 控制条目",
        handler=_stop, output=output, timeout=15.0)

    _register_places(registry, output)

    registry.add_command(
        TOOL_NAME, name="minecraft",
        rows=(("start", "开始会话"), ("stop", "结束会话")),
        resolve=_resolve,
        words=("start", "stop"),
        flags=(),
        examples=(":minecraft start", ":minecraft stop"))


def _register_places(registry, output) -> None:
    """坐标记忆：不依赖桥，直接用工具调用，会话结束后仍然保留。"""
    coord_args = {
        "x": {"type": "float", "required": False, "desc": "不传就用当前所站位置"},
        "y": {"type": "float", "required": False, "desc": "不传就用当前所站位置"},
        "z": {"type": "float", "required": False, "desc": "不传就用当前所站位置"},
    }
    registry.add_method(
        TOOL_NAME, "remember_place",
        "记住一个地点：家、矿洞入口、村庄。不传坐标就记当前所站位置，同名覆盖",
        handler=places.remember_place,
        args={"name": {"type": "str", "required": True, "desc": "地点名字"},
              "note": {"type": "str", "required": False, "desc": "备注，比如「有床和箱子」"},
              **coord_args},
        output=output, timeout=5.0)
    registry.add_method(
        TOOL_NAME, "list_places", "列出记过的地点；给 name 就只查这一个",
        handler=places.list_places,
        args={"name": {"type": "str", "required": False, "desc": "只查这个地点"}},
        output=output, timeout=5.0)
    registry.add_method(
        TOOL_NAME, "forget_place", "忘掉一个记过的地点",
        handler=places.forget_place,
        args={"name": {"type": "str", "required": True, "desc": "要忘掉的地点名字"}},
        output=output, timeout=5.0)


def _resolve(arg: str):
    action = (arg or "").strip().lower()
    if action in ("start", ""):
        return "start", {}
    if action == "stop":
        return "stop", {}
    raise ValueError("用法：:minecraft start|stop")


def _start():
    return start_playtogether(PLAYTOGETHER_ID)


def _stop():
    return stop_playtogether(PLAYTOGETHER_ID)
