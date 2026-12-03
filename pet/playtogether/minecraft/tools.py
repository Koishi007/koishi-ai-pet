"""会话工具：脚本入口与配套方法，随会话登记、结束后移除。"""

import logging

from pet.playtogether.bridge import BridgeError
from pet.playtogether.minecraft.voxel_view import color_legend, render_png_base64
from pet.tools.context import TOOL_CTX
from pet.tools.output import IMAGES_SCHEMA, ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"

# view 要等桥端采样完再本地渲染，比普通调用慢
VIEW_TIMEOUT_S = 30.0

# 桥的返回统一映射成三字段
OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
        "hint": {"type": "string", "x-role": "hint"},
    },
}

# view 在通用三字段外带渲染图
VIEW_OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["headline"],
    "properties": {**OUTPUT_SCHEMA["properties"], "images": IMAGES_SCHEMA},
}

# 会话期间才登记的方法：游戏内操作一律写进 script，其余是脚本的配套
SESSION_METHODS = ("script", "script_result", "cancel", "view")

# 本局登记进去的方法对象，退场时只删自己那一份
_attached: dict = {}

_SCRIPT_DESC = (
    "写一段 JS 按顺序做几件事，一次调用跑完整逻辑。可用 bot.<op名>(参数) 调任意动作，"
    "await 拿返回值；log() 记一行日志，sleep(毫秒) 等一会儿，return 的值会进回执")


def attach_tools(client) -> None:
    """会话开始：把本局入口登记成工具方法；`client` 是已握手的桥客户端。"""
    if TOOL_REGISTRY.get_tool(TOOL_NAME) is None:
        raise KeyError(f"工具未注册，命令载体应当先登记：{TOOL_NAME}")
    output = ToolOutputDefinition(schema=OUTPUT_SCHEMA)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "script", _SCRIPT_DESC,
        handler=_session_handler(client, "script", True),
        args={
            "code": {"type": "str", "required": True,
                     "desc": "一段 JS，最后 return 的值进回执"},
            "timeout": {"type": "float", "required": False,
                        "desc": "整段脚本的秒数上限，默认 120"},
        },
        timeout=35.0, output=output)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "script_result",
        "查看最近一次提交的脚本的结果，含每一步明细与失败原文；"
        "脚本在跑或排队就等最多 30 秒",
        handler=_session_handler(client, "script_result", False, call_timeout_s=33.0),
        timeout=35.0, output=output)
    for name, desc in (
            ("cancel", "取消当前脚本与排队动作"),):
        TOOL_REGISTRY.add_method(
            TOOL_NAME, name, desc,
            handler=_session_handler(client, name, False),
            timeout=15.0, output=output)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "view",
        "第一人称体素快照：把 bot 当前视角看到的方块轮廓渲染成图片，"
        "看周围地形、建筑、洞穴用它；body 附颜色与方块名的对照图例",
        handler=_view_handler(client),
        args={
            "radius": {"type": "int", "required": False,
                       "desc": "水平采样半径，格数，默认 24，最大 48"},
            "height": {"type": "int", "required": False,
                       "desc": "垂直采样高度，格数，默认 32，最大 64"},
        },
        timeout=20.0, output=ToolOutputDefinition(schema=VIEW_OUTPUT_SCHEMA))
    tool = TOOL_REGISTRY.get_tool(TOOL_NAME)
    _attached.clear()
    if tool is not None:
        _attached.update({name: tool.methods[name] for name in SESSION_METHODS
                          if name in tool.methods})


def detach_tools() -> None:
    """会话结束：移除本局登记的方法；start 与 stop 不受影响。"""
    tool = TOOL_REGISTRY.get_tool(TOOL_NAME)
    if tool is None:
        return
    for name, method in _attached.items():
        if tool.methods.get(name) is method:
            tool.methods.pop(name, None)
    _attached.clear()


def _session_handler(client, op_name: str, is_async: bool, call_timeout_s=None):
    """生成一个入口的 handler：同步入口返回桥的数据，异步入口只回报受理。"""

    def _handler(**kwargs):
        # 游戏调用一律 operate 帧，不按入口分读写
        TOOL_CTX.play_action_frame("operate", 0)
        try:
            if call_timeout_s is None:
                data = client.call(op_name, kwargs, tool_call_id=TOOL_CTX.current_call_id)
            else:
                data = client.call(op_name, kwargs, tool_call_id=TOOL_CTX.current_call_id,
                                   timeout_s=call_timeout_s)
        except BridgeError as e:
            reason = e.reason or e.code
            if is_async:
                return {"headline": f"{op_name} 未受理：{reason}",
                        "data": {"code": e.code},
                        "hint": "确认桥连接正常后重试"}
            return {"error": reason, "code": e.code, "hint": "确认桥连接正常后重试"}
        headline = data.get("headline") or (
            f"{op_name} 已受理" if is_async else f"{op_name} 完成")
        out = {"headline": headline, "body": data.get("body", ""), "data": data}
        hint = _hint_for(op_name, data)
        if hint:
            out["hint"] = hint
        return out

    return _handler


def _hint_for(op_name: str, data: dict) -> str:
    """按入口与脚本状态给出当轮的下一步提示；没有建议时返回空串。"""
    if op_name == "script":
        return "用 script_result 取结果"
    if op_name != "script_result":
        return ""
    state = (data.get("script") or {}).get("state")
    if not state:
        return "先用 script 提交一段脚本"
    if state == "queued":
        return "还在排队，稍后再查"
    if state == "running":
        return "还在跑，过一会儿再查"
    if state == "failed":
        return "失败原文在上面的正文里；改完重新提交 script"
    if state == "cancelled":
        return "被打断的脚本已停，要做的事重新提交 script"
    return ""


def _view_handler(client):
    """view 入口：桥端采样体素，本地渲染成图，随回执附颜色图例。"""

    def _handler(**kwargs):
        TOOL_CTX.play_action_frame("operate", 0)
        try:
            data = client.call("voxel_snapshot", kwargs,
                               tool_call_id=TOOL_CTX.current_call_id,
                               timeout_s=VIEW_TIMEOUT_S)
        except BridgeError as e:
            return {"error": e.reason or e.code, "code": e.code,
                    "hint": "确认桥连接正常后重试"}
        image = render_png_base64(data)
        legend = color_legend(data.get("palette") or [])
        return {
            "headline": data.get("headline") or "已渲染当前视角",
            "body": f"颜色图例：{legend}" if legend else "",
            "images": [{"base64": image, "mime": "image/png",
                        "caption": "bot 第一人称体素视图"}],
            "data": {"camera": data.get("camera") or {}},
        }

    return _handler
