"""会话工具：脚本入口与它的三个配套，随会话登记、结束后移除。"""

import logging

from pet.playtogether.bridge import BridgeError
from pet.tools.context import TOOL_CTX
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

TOOL_NAME = "minecraft"

# 桥的返回统一映射成三字段
OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
    },
}

# 会话期间才登记的方法：游戏内操作一律写进 script，另外三个是脚本的配套
SESSION_METHODS = ("script", "script_status", "state", "cancel")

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
    for name, desc in (
            ("script_status", "查脚本进度：每一步 op 的调用结果、脚本在不在跑、已跑多久"),
            ("state", "状态快照：坐标、血量、饥饿、背包、附近实体、最近聊天"),
            ("cancel", "取消当前脚本与排队动作")):
        TOOL_REGISTRY.add_method(
            TOOL_NAME, name, desc,
            handler=_session_handler(client, name, False),
            timeout=15.0, output=output)


def detach_tools() -> None:
    """会话结束：移除本局登记的方法；start 与 stop 不受影响。"""
    tool = TOOL_REGISTRY.get_tool(TOOL_NAME)
    if tool is None:
        return
    for name in SESSION_METHODS:
        tool.methods.pop(name, None)


def _session_handler(client, op_name: str, is_async: bool):
    """生成一个入口的 handler：同步入口返回桥的数据，异步入口只回报受理。"""

    def _handler(**kwargs):
        # 游戏调用一律 operate 帧，不按入口分读写
        TOOL_CTX.play_action_frame("operate", 0)
        try:
            data = client.call(op_name, kwargs, tool_call_id=TOOL_CTX.current_call_id)
        except BridgeError as e:
            if is_async:
                return {"headline": f"{op_name} 未受理：{e.code}",
                        "data": {"code": e.code}}
            raise
        headline = data.get("headline") or (
            f"{op_name} 已受理" if is_async else f"{op_name} 完成")
        return {"headline": headline, "body": data.get("body", ""), "data": data}

    return _handler
