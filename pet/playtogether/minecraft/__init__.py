"""Minecraft 子包：工具载体、start/stop 方法、终端命令、输入类型与游戏条目登记。"""

import logging

from pet.playtogether.playtogether_catalog import register_playtogether
from pet.playtogether.launcher import start_playtogether, stop_playtogether
from pet.playtogether.input_types import Delivery, register as register_type
from pet.playtogether.minecraft.core import MinecraftAdapter
from pet.playtogether.minecraft.minecraft_prompt import event_hint
from pet.playtogether.minecraft.tools import OUTPUT_SCHEMA
from pet.tools.context import TOOL_CTX
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"
PLAYTOGETHER_ID = "minecraft"

NODE_PACKAGES = ("ws", "mineflayer", "mineflayer-pathfinder",
                 "mineflayer-collectblock", "mineflayer-auto-eat",
                 "mineflayer-armor-manager", "mineflayer-tool",
                 "mineflayer-totem-auto",
                 "@nxg-org/mineflayer-auto-buff",
                 "mineflayer-mouse", "prismarine-recipe", "vec3")
PYTHON_MODULES = ("websockets",)

# 游戏专属输入类型：名字是 Minecraft 的概念，换一款游戏由那款游戏的子包登记
# 每行：类型、投递档、恒急、打断当前动作、玩家话语、只活这一轮、运行记录标题。
# 世界事件只在触发它的那一轮呈现；chat 与 whisper 是玩家话语，要跨轮可见。
# 运行记录标题用客观说法，不带人称：模型看着的 label 在 minecraft_prompt 的 _EVENT_HINTS
_PLAYTOGETHER_EVENT_TYPES = (
    ("minecraft_chat", Delivery.STEER, True, True, True, False, "玩家发言"),
    ("chat overheard", Delivery.AMBIENT, False, False, False, True, "旁人闲聊"),
    # 挨打与锁定只叫醒、不停手：还手时被打断会让战斗半途而废
    ("hurt", Delivery.STEER, True, False, False, True, "角色受伤"),
    ("targeted", Delivery.STEER, True, False, False, True, "被敌对生物锁定"),
    ("death", Delivery.STEER, True, False, False, True, "角色死亡"),
    ("respawn", Delivery.STEER, True, False, False, True, "角色重生"),
    ("inventory", Delivery.AMBIENT, False, False, False, True, "背包变化"),
    ("advancement", Delivery.AMBIENT, False, False, False, True, "达成进度"),
    # 本地反应层自己处置过的险情：常态只告知，险情由桥标 urgent 升格
    ("reaction", Delivery.NOTICE, False, False, False, True, "本能反应"),
    # 伤害来源推断：比「掉血了」多一个「谁打的」，供模型判断要不要还手
    ("hurt_source", Delivery.AMBIENT, False, False, False, True, "伤害来源"),
    # 昼夜切换：只在白天与夜晚交替时报一次
    ("daytime", Delivery.AMBIENT, False, False, False, True, "昼夜变化"),
    # 主人走近：在范围外待够时间后走进 4 格才报，判定在桥侧，非主人由 hear_filter 丢掉
    ("player_near", Delivery.STEER, True, False, False, True, "玩家靠近"),
    # 主人被打：附近玩家受伤单独报，非主人由 hear_filter 丢掉
    ("owner_hurt", Delivery.STEER, True, False, False, True, "玩家受击"),
    # 桥自身的接入故障：插件没加载上、握手失败这类，模型要知道哪项能力缺了
    ("bridge_error", Delivery.NOTICE, False, False, False, True, "控制故障"),
    # 不死图腾被消耗：血刚见过底，模型要立刻知道
    ("totem_pop", Delivery.STEER, True, False, False, True, "图腾触发"),
    # 私聊：单聊只发给一个人，与公共聊天同样打断当前动作
    ("minecraft_whisper", Delivery.STEER, True, True, True, False, "玩家私聊"),
    # 玩家进出：进服那一刻的名单同步由桥侧过滤，这里只接真实进出
    ("player_joined", Delivery.AMBIENT, False, False, False, True, "玩家上线"),
    ("player_left", Delivery.AMBIENT, False, False, False, True, "玩家离线"),
    # 天气：下雨与打雷各报一次
    ("weather", Delivery.AMBIENT, False, False, False, True, "天气变化"),
    # 被传送：坐标突变，之前记的路与目标都作废
    ("teleport", Delivery.STEER, True, False, False, True, "位置突变"),
    # 耐久见底：工具再挖几下就没，护甲也快报废
    ("durability", Delivery.NOTICE, False, False, False, True, "工具或护甲低耐久"),
    # 天黑预告：比昼夜切换早约一分钟，留出收尾与回庇护所的时间
    ("dusk", Delivery.AMBIENT, False, False, False, True, "天色将暗"),
)

def register(registry=None) -> None:
    """登记工具载体、命令、输入类型与本游戏条目。重复调用无副作用。"""
    registry = registry or TOOL_REGISTRY
    _register_types()
    register_playtogether(PLAYTOGETHER_ID, "Minecraft", panel_factory=_make_panel,
                          adapter_factory=MinecraftAdapter,
                          node_packages=NODE_PACKAGES, python_modules=PYTHON_MODULES)
    if registry.get_tool(TOOL_NAME) is not None:
        return
    _register_tool(registry)


def _make_panel(session):
    """面板延迟创建：本模块零 Qt，面板在用到时才导入；会话由创建处注入。"""
    from pet.playtogether.minecraft.panel import MinecraftPanel

    return MinecraftPanel(session)


def _register_types() -> None:
    for row in _PLAYTOGETHER_EVENT_TYPES:
        type_id, delivery, urgent, interrupts, from_owner, ephemeral, log_title = row
        label, hint = event_hint(type_id)
        try:
            register_type(type_id, delivery, always_urgent=urgent, ephemeral=ephemeral,
                          from_owner=from_owner, interrupts=interrupts,
                          owner=PLAYTOGETHER_ID, label=label, hint=hint,
                          log_title=log_title)
        except ValueError:
            continue  # 已登记过


def _register_tool(registry) -> None:
    """`meta=True` 让工具不进右键菜单与 tool_search 管理列表；这类工具要先连桥、填地址、点开始才能用。"""
    registry.register(
        TOOL_NAME,
        "Minecraft 一起玩：连上服务器后由游戏会话驱动，不按单次调用使用",
        group=TOOL_NAME, meta=True, side_effect=True, serial=True)

    output = ToolOutputDefinition(schema=OUTPUT_SCHEMA)
    registry.add_method(
        TOOL_NAME, "start", "开始会话：检查开关后拉起控制桥",
        handler=_start, output=output, timeout=45.0)
    registry.add_method(
        TOOL_NAME, "stop", "结束会话：投递 end 控制条目",
        handler=_stop, output=output, timeout=15.0)

    registry.add_command(
        TOOL_NAME, name="minecraft",
        rows=(("start", "开始会话"), ("stop", "结束会话")),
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
    """开始会话；模型工具调用带 tool_call_id，终端命令不带。"""
    return start_playtogether(PLAYTOGETHER_ID, from_turn=bool(TOOL_CTX.current_call_id))


def _stop():
    return stop_playtogether(PLAYTOGETHER_ID)
