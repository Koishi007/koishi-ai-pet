"""能力发现：把桥上报的 op 清单转成工具方法。

桥在 `ready` 事件里给出 ops，每个 op 转成一个工具方法；`async` 为真时方法只负责受理。
新增游戏只要桥上报 op 清单，这里的注册代码不动。
"""

import logging

from pet.playtogether.game_bridge import BridgeError, tool_timeout_for
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

# op 统一映射成三字段，与 §7.4 的输出契约一致
OP_OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline",
                     "description": "一句话结论，进历史记录"},
        "body": {"type": "string", "x-role": "body", "description": "人可读详情"},
        "data": {"type": "object", "x-role": "data",
                 "description": "结构化数值，不进历史"},
    },
}

# 桥的 args 声明是 {名字: 类型}，类型以 ? 结尾表示可选
_TYPE_MAP = {"number": "float", "integer": "int", "string": "str",
             "boolean": "bool", "object": "dict", "array": "list"}


def op_args_schema(raw: dict | None) -> dict:
    """把桥的 {名字: 类型} 转成工具层的参数声明。"""
    schema = {}
    for name, type_name in (raw or {}).items():
        declared = str(type_name or "string")
        required = not declared.endswith("?")
        type_key = declared.rstrip("?")
        schema[name] = {
            "type": _TYPE_MAP.get(type_key, "str"),
            "required": required,
            "desc": f"桥侧声明为 {type_key}",
        }
    return schema


def _make_handler(client, op_name: str, is_async: bool):
    """生成一个 op 的 handler：同步 op 返回桥的数据，异步 op 只回报受理。"""

    def _handler(**kwargs):
        try:
            data = client.call(op_name, kwargs)
        except BridgeError as e:
            if is_async:
                return {"headline": f"{op_name} 未受理：{e.code}", "data": {"code": e.code}}
            raise
        headline = data.get("headline") or (
            f"{op_name} 已受理" if is_async else f"{op_name} 完成")
        return {"headline": headline, "body": data.get("body", ""), "data": data}

    return _handler


def register_ops(client, tool_name: str, ops: list) -> list[str]:
    """把 op 清单注册成工具方法，返回注册的方法名。

    同名方法重复注册会覆盖：重连后 op 清单可能与上次不同。
    """
    tool = TOOL_REGISTRY.get_tool(tool_name)
    if tool is None:
        raise KeyError(f"工具未注册，命令载体应当先登记：{tool_name}")

    registered = []
    output = ToolOutputDefinition(schema=OP_OUTPUT_SCHEMA)
    for op in ops or []:
        op_name = op.get("name")
        if not op_name:
            continue
        is_async = bool(op.get("async"))
        TOOL_REGISTRY.add_method(
            tool_name, op_name, op.get("desc", ""),
            handler=_make_handler(client, op_name, is_async),
            args=op_args_schema(op.get("args")),
            timeout=tool_timeout_for(op.get("timeout")),
            output=output,
        )
        registered.append(op_name)
    logger.info(f"[playtogether] {tool_name} ops registered: {registered}")
    return registered


def clear_ops(tool_name: str, keep: tuple[str, ...] = ()) -> None:
    """清掉动态注册的 op 方法，保留命令载体。

    会话结束后调用，避免桌面场景的 `to_tool_specs` 里出现游戏动作。
    """
    tool = TOOL_REGISTRY.get_tool(tool_name)
    if tool is None:
        return
    for name in list(tool.methods):
        if name not in keep:
            del tool.methods[name]
