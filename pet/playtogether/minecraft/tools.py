"""会话工具：脚本入口与配套方法，随会话登记、结束后移除。"""

import logging

from pet.playtogether.bridge import BridgeError
from pet.playtogether.minecraft.guidance import (names as guidance_names,
                                                 resolve as guidance_resolve,
                                                 text as guidance_text,
                                                 topics as guidance_topics)
from pet.playtogether.minecraft.voxel_view import color_legend, render_png_base64
from pet.tools.context import TOOL_CTX
from pet.tools.output import IMAGES_SCHEMA, ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"

# view 要等桥端采样完再本地渲染，比普通调用慢
VIEW_TIMEOUT_S = 30.0

# 桥端单段脚本上限 300 秒，调用超时多留 5 秒收尾
SCRIPT_CALL_TIMEOUT_S = 305.0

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

# 会话期间才登记的方法：游戏内操作一律写进 script，其余是脚本与视角的配套
SESSION_METHODS = ("script", "cancel", "view", "guidance")

# 本局登记进去的方法对象，退场时只删自己那一份
_attached: dict = {}

_SCRIPT_DESC = (
    "写一段 JS 按顺序做几件事，一次调用跑完整逻辑，跑完才回执。可用 bot.<op名>(参数) 调任意动作，"
    "await 拿返回值；log() 记一行日志，sleep(毫秒) 等一会儿，return 的值会进回执")


def attach_tools(client) -> None:
    """会话开始：把本局入口登记成工具方法；`client` 是已握手的桥客户端。"""
    if TOOL_REGISTRY.get_tool(TOOL_NAME) is None:
        raise KeyError(f"工具未注册，命令载体应当先登记：{TOOL_NAME}")
    output = ToolOutputDefinition(schema=OUTPUT_SCHEMA)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "script", _SCRIPT_DESC,
        handler=_session_handler(client, "script", call_timeout_s=SCRIPT_CALL_TIMEOUT_S),
        args={
            "code": {"type": "str", "required": True,
                     "desc": "一段 JS，最后 return 的值进回执"},
            "timeout": {"type": "float", "required": False,
                        "desc": "整段脚本的秒数上限，默认 120，最长 300"},
        },
        timeout=SCRIPT_CALL_TIMEOUT_S + 5.0, output=output)
    for name, desc in (
            ("cancel", "中止正在跑的脚本，只在怀疑脚本卡死时用"),):
        TOOL_REGISTRY.add_method(
            TOOL_NAME, name, desc,
            handler=_session_handler(client, name),
            timeout=15.0, output=output)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "guidance", _guidance_desc(),
        handler=_guidance_handler(),
        args={"topic": {"type": "str", "required": False,
                        "desc": "主题名，如 build、mine、farm"}},
        timeout=10.0, output=output)
    TOOL_REGISTRY.add_method(
        TOOL_NAME, "view",
        "第一人称体素快照：把 bot 当前视角看到的方块轮廓渲染成图片，"
        "看周围地形、建筑、洞穴用它；渲染以当前视线为中心，用前先 `bot.look` 或 `bot.look_at` 把视角调到位，"
        "body 附颜色与方块名的对照图例",
        handler=_view_handler(client),
        args={
            "radius": {"type": "int", "required": False,
                       "desc": "水平采样半径，格数，默认 24，最大 48"},
            "height": {"type": "int", "required": False,
                       "desc": "垂直采样高度，格数，默认 32，最大 64"},
        },
        timeout=VIEW_TIMEOUT_S + 5.0, output=ToolOutputDefinition(schema=VIEW_OUTPUT_SCHEMA))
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


def _session_handler(client, op_name: str, call_timeout_s=None):
    """生成一个入口的 handler：阻塞到桥端给出结果，失败按错误通道交回。"""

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
            return {"error": e.reason or e.code, "code": e.code,
                    "hint": _failure_hint(e.code)}
        return {"headline": data.get("headline") or f"{op_name} 完成",
                "body": data.get("body", ""), "data": data}

    return _handler


# 失败回执的下一步：脚本层的码只有这几个，op 级失败已由沙箱收成 op_failed
_SCRIPT_HINTS = {
    "script_syntax": "脚本语法错：按 reason 指出的行改写法",
    "script_runtime": "脚本运行出错：按 reason 里的出错行与异常消息改，再重新提交",
    "op_failed": "脚本里有 op 没成功：按 reason 看出错行与已跑步骤，改这一步再提交",
    "script_low_health": "血量掉到六成以下且身边有怪，脚本自己收手了：先处理威胁或回血，再重提剩下的动作",
    "script_invalid": "脚本内容为空或不可执行：写一段有实际动作的代码",
    "script_busy": "上一段脚本还在跑：等它结束再提交",
    "script_cancelled": "脚本被停（超时或被打断）：要做的事拆小或重新提交",
    "cancelled": "脚本被停（超时或被打断）：要做的事拆小或重新提交",
    "timeout": "脚本超过时限被停：拆成小段再提交",
    "not_connected": "桥断开：等重连后再试",
    "disconnected": "桥断开：等重连后再试",
}

def _failure_hint(code: str) -> str:
    """失败回执的下一步：按错误码给方向，认不出的按连接问题处理。"""
    return _SCRIPT_HINTS.get(code) or "确认桥连接正常后重试"


def _guidance_desc() -> str:
    """工具描述：可选主题从 guidance_docs 目录现取，名字与真实 topic 一致。"""
    options = "、".join(key for key, _ in guidance_names())
    return (f"按主题取一份操作指引。topic 只填下面之一：{options}；省略 topic 返回主题清单。"
            "要同时看多个主题，并行调用这个工具。")


def _guidance_handler():
    """guidance 入口：正文从 guidance_docs/*.md 取，不走桥。"""

    def _handler(**kwargs):
        topic = str(kwargs.get("topic") or "").strip()
        key = guidance_resolve(topic)
        body = guidance_text(topic)
        if key and key in guidance_topics():
            return {"headline": f"指引：{key}", "body": body}
        return {"headline": "操作指引主题清单", "body": body}

    return _handler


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
