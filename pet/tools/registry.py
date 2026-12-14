"""工具注册表 — 自动发现、注册、描述可用工具，并聚合工具登记的终端命令。"""

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Any, Optional

from pet.tools.meta import register_all
from pet.tools.output import ToolOutputDefinition

logger = logging.getLogger(__name__)


@dataclass
class ToolMethod:
    name: str
    description: str
    output: "ToolOutputDefinition"  # 输出契约，注册时必须声明
    args: dict = field(default_factory=dict)
    handler: Callable = None
    timeout: float = 30.0
    # 动态参数 schema：下发工具声明时现算，返回 args 字典
    dynamic_args: Callable = None


@dataclass
class ToolDef:
    name: str
    description: str
    methods: dict[str, ToolMethod] = field(default_factory=dict)
    menu_items: list[dict] = field(default_factory=list)
    file_actions: list[dict] = field(default_factory=list)
    groups: frozenset[str] = frozenset({"default"})
    meta: bool = False  # 元工具：系统内置，不可禁用、不出现在工具管理列表
    side_effect: bool = False  # 是否对外产生副作用（点赞、写文件等），用于崩溃窗口判定
    serial: bool = False  # 同一轮内的调用有跨调用会话依赖，须按模型给出的顺序串行执行


@dataclass(frozen=True)
class ToolCommand:
    """工具注册的终端命令。"""

    name: str
    rows: tuple[tuple[str, str], ...]
    # 参数文本转成方法名与参数字典，不合法时抛 ValueError
    resolve: Callable[[str], tuple[str, dict]]
    words: tuple[str, ...] = ()
    paths: bool = False
    examples: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    values: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _groups_of(group) -> frozenset[str]:
    """分组参数归一：单个名字或一组名字；缺省归到 default。"""
    if not group:
        return frozenset({"default"})
    if isinstance(group, str):
        return frozenset({group})
    names = frozenset(str(name) for name in group if name)
    return names or frozenset({"default"})




class ToolRegistry:

    def __init__(self):
        self._lock = threading.RLock()
        self._tools: dict[str, ToolDef] = {}
        self._disabled: set[str] = set()
        self._commands: dict[str, tuple[str, ToolCommand]] = {}
        register_all(self)

    def _tools_snapshot(self) -> list["ToolDef"]:
        """当前已注册工具的列表快照。"""
        with self._lock:
            return list(self._tools.values())

    def register(self, tool_name: str, description: str, group=None,
                 meta: bool = False, side_effect: bool = False,
                 serial: bool = False) -> "ToolDef":
        """登记一个工具；`group` 收单个分组名，也收一组名字。"""
        tool = ToolDef(name=tool_name, description=description, meta=meta,
                       side_effect=side_effect, serial=serial,
                       groups=_groups_of(group))
        with self._lock:
            self._tools[tool_name] = tool
        return tool

    def is_serial(self, full_name: str) -> bool:
        """工具是否要求同批串行；未注册的工具按不需要处理。"""
        tool = self._tools.get(full_name.split("__", 1)[0])
        return bool(tool is not None and tool.serial)

    def is_side_effect(self, full_name: str) -> bool:
        """工具是否有对外副作用；未注册的工具按有副作用处理。"""
        tool = self._tools.get(full_name.split("__", 1)[0])
        return True if tool is None else tool.side_effect

    def add_method(self, tool_name: str, method_name: str,
                   description: str, handler: Callable, args: dict = None,
                   timeout: float = None, dynamic_args: Callable = None, *,
                   output: "ToolOutputDefinition"):
        """注册方法；output 必填，缺失直接报错。"""
        if output is None:
            raise ValueError(f"{tool_name}__{method_name} 必须声明 output")
        with self._lock:
            tool = self._tools[tool_name]
            tool.methods[method_name] = ToolMethod(
                name=method_name, description=description, output=output,
                args=args or {}, handler=handler,
                timeout=timeout if timeout is not None else 30.0,
                dynamic_args=dynamic_args,
            )

    def add_menu_action(self, tool_name: str, label: str,
                        handler: Callable):
        """注册一个工具右键子菜单项。handler 在点击时调用。"""
        tool = self._tools[tool_name]
        tool.menu_items.append({"label": label, "handler": handler})
        logger.info(f"[ToolRegistry] menu item added: {tool_name} > {label}")

    def add_file_action(self, tool_name: str, action_id: str, label: str,
                        handler: Callable, accepts: str = "any",
                        needs_content: bool = True):
        """注册文件动作：accepts 取 text、image 或 any，拖入文件后由文件气泡渲染成按钮。"""
        tool = self._tools[tool_name]
        tool.file_actions.append({"tool": tool_name, "id": action_id, "label": label,
                                  "handler": handler, "accepts": accepts,
                                  "needs_content": bool(needs_content)})
        logger.info(f"[ToolRegistry] file action added: {tool_name} > {label}")

    def file_actions(self) -> list[dict]:
        """返回已注册且已启用的工具声明的文件动作。"""
        actions: list[dict] = []
        for tool in self._tools_snapshot():
            if tool.file_actions and self.is_enabled(tool.name):
                actions.extend(tool.file_actions)
        return actions

    def add_command(self, tool_name: str, *, name: str,
                    rows: tuple[tuple[str, str], ...],
                    resolve: Callable[[str], tuple[str, dict]],
                    words: tuple[str, ...] = (),
                    paths: bool = False,
                    examples: tuple[str, ...] = (),
                    aliases: tuple[str, ...] = (),
                    flags: tuple[str, ...] = (),
                    values: dict[str, tuple[str, ...]] = None) -> None:
        """注册终端命令，由终端窗口按冒号前缀分发；resolve 只解析参数，调用走 ToolExecutor。"""
        with self._lock:
            if tool_name not in self._tools:
                raise KeyError(f"未注册的工具：{tool_name}")
            if name in self._commands:
                logger.warning(f"[ToolRegistry] 终端命令重名，忽略：{name}")
                return
            self._commands[name] = (tool_name, ToolCommand(
                name=name, rows=rows, resolve=resolve,
                words=tuple(words), paths=bool(paths), examples=tuple(examples),
                aliases=tuple(aliases), flags=tuple(flags), values=dict(values or {})))
        logger.info(f"[ToolRegistry] terminal command added: {name} ({tool_name})")

    def commands(self) -> list[tuple[str, "ToolCommand"]]:
        """已启用工具注册的终端命令，按注册顺序。"""
        with self._lock:
            entries = list(self._commands.values())
        return [(tool, command) for tool, command in entries
                if self.is_enabled(tool)]

    def get_tool(self, tool_name: str) -> "ToolDef | None":
        """按名称取工具定义，未注册返回 None。"""
        return self._tools.get(tool_name)

    def get_method(self, full_name: str) -> ToolMethod | None:
        """通过 'tool_name.method_name' 获取方法对象。"""
        parts = full_name.split("__", 1)
        if len(parts) != 2:
            return None
        tool_name, method_name = parts
        if not self.is_enabled(tool_name):
            return None
        tool = self._tools.get(tool_name)
        if not tool:
            return None
        return tool.methods.get(method_name)

    def get_handler(self, full_name: str) -> Callable | None:
        method = self.get_method(full_name)
        return method.handler if method else None

    @property
    def enabled_tools(self) -> list["ToolDef"]:
        return [t for t in self._tools_snapshot() if self.is_enabled(t.name)]

    @property
    def tool_names(self) -> list[str]:
        return [tool.name for tool in self._tools_snapshot()]

    def is_enabled(self, tool_name: str) -> bool:
        return tool_name not in self._disabled

    def set_enabled(self, tool_name: str, enabled: bool):
        if enabled:
            self._disabled.discard(tool_name)
            logger.info(f"[Tool] enabled: {tool_name}")
        else:
            self._disabled.add(tool_name)
            logger.info(f"[Tool] disabled: {tool_name}")

    @property
    def disabled_set(self) -> set[str]:
        return set(self._disabled)

    def get_groups(self) -> list[str]:
        """返回所有已注册的分组名，去重排序。"""
        return sorted({grp for tool in self._tools_snapshot() for grp in tool.groups})

    def get_tools_by_group(self, group: str) -> list["ToolDef"]:
        """返回属于指定分组的工具；多分组工具在它所在的每个分组里都出现。"""
        return [t for t in self._tools_snapshot() if group in t.groups]

    def get_tool_group(self, tool_name: str) -> str:
        """返回工具的展示分组：有 default 就是 default，否则取排序第一个。"""
        tool = self._tools.get(tool_name)
        if tool is None:
            return "default"
        if "default" in tool.groups:
            return "default"
        return sorted(tool.groups)[0]

    _TYPE_TO_JSON_SCHEMA = {
        "str": "string",
        "int": "integer",
        "float": "number",
        "bool": "boolean",
        "list": "array",
        "dict": "object",
        "any": "string",
    }

    def to_tool_specs(self, groups: set[str] | None = None) -> list[dict]:
        """把已注册工具转换成与协议无关的工具声明。"""
        tools = []
        for tool in self.enabled_tools:
            if groups is not None and not (tool.groups & groups):
                continue
            with self._lock:
                methods = list(tool.methods.items())
            for method_name, method in methods:
                args = method.dynamic_args() if method.dynamic_args else method.args
                properties = {}
                required = []
                for arg_name, spec in args.items():
                    # available 为假时不下发该参数
                    available = spec.get("available")
                    if available is not None and not available():
                        continue
                    py_type = spec.get("type", "str")
                    json_type = self._TYPE_TO_JSON_SCHEMA.get(py_type, "string")
                    prop = {
                        "type": json_type,
                        "description": spec.get("desc", spec.get("description", "")),
                    }
                    if "default" in spec:
                        prop["default"] = spec["default"]
                    if "enum" in spec:
                        prop["enum"] = spec["enum"]
                    # items 原样透传：跨参数声明不通用，只给数组型参数补充元素结构
                    if "items" in spec:
                        prop["items"] = spec["items"]
                    properties[arg_name] = prop
                    if spec.get("required"):
                        required.append(arg_name)
                # 通用可选参数：aside 不传给 handler
                properties["aside"] = {
                    "type": "string",
                    "description": "（可选）调用此工具时的自言自语，按你的人格口吻说一句，只让用户理解你正在做什么，不会作为对用户的正式回复；不想说可不填",
                }
                tools.append({
                    "name": f"{tool.name}__{method_name}",
                    "description": method.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                })
        return tools


TOOL_REGISTRY = ToolRegistry()


def food_tool_available() -> bool:
    """觅食工具是否已注册且启用；贴边时该工具被禁用。"""
    return TOOL_REGISTRY.get_tool("food") is not None and TOOL_REGISTRY.is_enabled("food")

