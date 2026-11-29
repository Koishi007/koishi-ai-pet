"""能力发现：把桥上报的 op 清单转成工具方法；新增游戏不改这里的注册代码。"""

import logging

from pet.playtogether.bridge import BridgeError, tool_timeout_for
from pet.tools.context import TOOL_CTX
from pet.tools.output import ToolOutputDefinition
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

# 每个工具由 register_ops 登记的动态方法名，清理由它决定
_REGISTERED: dict[str, list[str]] = {}

# op 统一映射成三字段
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

# 只读查询用 read 帧，其余用 operate 帧，与桌面工具的表现一致
_READ_FRAME = frozenset({
    "state", "find_block", "players", "task", "scoreboard", "read_sign", "recipe",
})

# 结构复杂的参数补一句说明：桥侧声明只有类型，讲不清内部形状
_ARG_DESC = {
    "plan": {"steps": '动作数组，每项 {"op": "动作名", "args": {...}}，按顺序执行'},
}


def op_args_schema(raw: dict | None, op_name: str = "") -> dict:
    """把桥的 {名字: 类型} 转成工具层的参数声明。"""
    described = _ARG_DESC.get(op_name, {})
    schema = {}
    for name, type_name in (raw or {}).items():
        declared = str(type_name or "string")
        required = not declared.endswith("?")
        type_key = declared.rstrip("?")
        schema[name] = {
            "type": _TYPE_MAP.get(type_key, "str"),
            "required": required,
            "desc": described.get(name) or f"桥侧声明为 {type_key}",
        }
    return schema


def _frame_for(op_name: str) -> str:
    """该 op 对应的桌宠动作帧。"""
    return "read" if op_name in _READ_FRAME else "operate"


def _make_handler(client, op_name: str, is_async: bool):
    """生成一个 op 的 handler：同步 op 返回桥的数据，异步 op 只回报受理。"""

    def _handler(**kwargs):
        TOOL_CTX.play_action_frame(_frame_for(op_name), 0)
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
    """把 op 清单注册成工具方法，返回注册的方法名；同名重复注册覆盖。"""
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
            args=op_args_schema(op.get("args"), op_name),
            timeout=tool_timeout_for(op.get("timeout")),
            output=output,
        )
        registered.append(op_name)
    _REGISTERED[tool_name] = registered
    logger.info(f"[playtogether] {tool_name} ops registered: {registered}")
    return registered


def clear_ops(tool_name: str, keep: tuple[str, ...] = ()) -> None:
    """只清掉 `register_ops` 动态登记的方法，静态方法不受影响。"""
    tool = TOOL_REGISTRY.get_tool(tool_name)
    names = _REGISTERED.pop(tool_name, [])
    if tool is None:
        return
    for name in names:
        if name in keep:
            continue
        tool.methods.pop(name, None)
