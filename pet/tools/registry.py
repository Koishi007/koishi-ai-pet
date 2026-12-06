"""工具注册表 — 自动发现、注册、描述可用工具，并聚合工具登记的终端命令。"""

import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Any, Optional

from pet.config import config
from pet.terminal.runner import get_runner
from pet.tools.context import TOOL_CTX
from pet.tools.output import PAGINATION_SCHEMA, ToolOutputDefinition

logger = logging.getLogger(__name__)


@dataclass
class ToolMethod:
    name: str
    description: str
    output: "ToolOutputDefinition"  # 输出契约，注册时必须声明
    args: dict = field(default_factory=dict)
    handler: Callable = None
    timeout: float = 30.0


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
    """工具注册的终端命令。

    rows 是帮助里逐行展示的 (用法, 说明)，子命令各占一行；examples 是帮助末尾的
    示例行；resolve 把命令后的参数文本翻成 (方法名, 参数)，参数不合法时抛 ValueError，
    由调用方转成用法提示；    words 是第一个参数的候选，values 是「子命令 → 位置参数候选」，flags 是选项名，
    paths 表示参数按程序名与路径补全，aliases 是命令别名。
    """

    name: str
    rows: tuple[tuple[str, str], ...]
    resolve: Callable[[str], tuple[str, dict]]
    words: tuple[str, ...] = ()
    paths: bool = False
    examples: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    values: dict[str, tuple[str, ...]] = field(default_factory=dict)


_SEARCH_SPLIT = re.compile(r"[\s,，、;；/|+&]+")

# 单次搜索最多返回的工具数
_MAX_SEARCH_RESULTS = 5

_HEADLINE = {"type": "string", "x-role": "headline",
             "description": "一句话结论，进历史记录"}

FOOD_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "data": {"type": "object", "x-role": "data",
                 "description": "食物位置与相对宠物的偏移"},
    },
}

GAME_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "hint": {"type": "string", "x-role": "hint",
                       "description": "下一步该传什么参数"},
        "ended": {"type": "boolean", "x-role": "data",
                  "description": "本局是否结束"},
        "won": {"x-role": "data",
                "description": "胜负：true 获胜，false 失败，null 平局或未分胜负"},
        "data": {"type": "object", "x-role": "data",
                 "description": "对局状态与游戏专属字段"},
    },
}

SEARCH_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body", "description": "命中的工具与方法清单"},
        "hint": {"type": "string", "x-role": "hint",
                       "description": "下一步该直接调用哪个函数"},
        "groups": {"type": "array", "x-role": "suppress",
                   "description": "命中的工具分组，供行为层激活"},
    },
}

GROUPS_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body", "description": "按分组列出的工具清单"},
    },
}

# 一起玩会话的工具分组名
PLAYTOGETHER_TOOL_GROUP = "playtogether"

# 桌面模式的工具发现与搜索都不列这些分组
GROUP_NOT_TO_LIST = frozenset({PLAYTOGETHER_TOOL_GROUP})

RECALL_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body", "description": "每条记忆一行"},
        "pagination": {**PAGINATION_SCHEMA},
    },
}

MEMORIZE_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body", "description": "写进去的那条记忆"},
    },
}

PLAN_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "plan": {"type": "object", "x-role": "data",
                 "description": "计划头与全部节点：goal、created、nodes[{id,text,status,created,updated}]"},
    },
}

# plan 工具的步骤状态与步数上限：参数声明与失败提示共用
PLAN_STATUSES = ("pending", "in_progress", "completed")
PLAN_MAX_ITEMS = 5

TERMINAL_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body",
                 "description": "标准输出与标准错误，已截断"},
        "exit_code": {"type": "integer", "x-role": "data",
                      "description": "退出码，非零表示命令自己报错"},
        "hint": {"type": "string", "x-role": "hint",
                 "description": "下一步该传什么参数"},
    },
}

TERMINAL_LIST_OUTPUT = {
    "type": "object",
    "required": ["headline", "body"],
    "properties": {
        "headline": _HEADLINE,
        "body": {"type": "string", "x-role": "body",
                 "description": "允许命令、解释器与工作目录根，每行一项"},
        "platform": {"type": "string", "x-role": "data",
                     "description": "Windows / Linux / macOS"},
        "sandbox_root": {"type": "string", "x-role": "data",
                         "description": "模型命令的工作目录根，cwd 只能落在它及其子目录"},
        "allowed": {"type": "array", "x-role": "data",
                    "description": "默认命令与额外命令的「程序 + 参数」，附 installed 标记"},
        "interpreters": {"type": "array", "x-role": "data",
                         "description": "一律转询问的解释器名单"},
        "deny_categories": {"type": "array", "x-role": "data",
                            "description": "危险模式覆盖的类别名"},
        "shell_mode": {"type": "boolean", "x-role": "data",
                       "description": "TERMINAL_ALLOW_SHELL 是否开启"},
        "mode": {"type": "string", "x-role": "data",
                 "description": "当前档位"},
    },
}

# shell 参数的可选值按平台生成，POSIX 上不出现 pwsh / cmd
SHELL_ARG_VALUES = ["", "pwsh", "cmd"] if os.name == "nt" else ["", "sh", "bash"]


def _search_normalize(text: str) -> str:
    """搜索归一化：小写并去掉全部空白。"""
    return "".join((text or "").lower().split())


def _groups_of(group) -> frozenset[str]:
    """分组参数归一：单个名字或一组名字；缺省归到 default。"""
    if not group:
        return frozenset({"default"})
    if isinstance(group, str):
        return frozenset({group})
    names = frozenset(str(name) for name in group if name)
    return names or frozenset({"default"})


def _search_terms(keyword: str) -> list[str]:
    """按空白与常见分隔符把关键词拆成词，归一化后丢弃空串。"""
    return [t for t in (_search_normalize(part) for part in _SEARCH_SPLIT.split(keyword or "")) if t]


def _tool_search_text(tool: "ToolDef") -> str:
    """工具的可搜索文本：名称、分组、描述，以及每个方法的短名与全名。"""
    parts = [tool.name, *sorted(tool.groups), tool.description]
    for method in tool.methods.values():
        parts.append(method.name)
        # 全名也进索引
        parts.append(f"{tool.name}__{method.name}")
        parts.append(method.description)
    return _search_normalize(" ".join(parts))


def _resolve_memory_command(arg: str) -> tuple[str, dict]:
    """把 `:memory search <keyword>` 翻成 recall__search 的参数。"""
    parts = str(arg or "").split(None, 1)
    if len(parts) < 2 or parts[0].lower() != "search":
        raise ValueError("缺少参数：检索关键词")
    return "search", {"query": parts[1].strip(), "limit": 5}


class ToolRegistry:

    def __init__(self):
        self._lock = threading.RLock()
        self._tools: dict[str, ToolDef] = {}
        self._disabled: set[str] = set()
        self._commands: dict[str, tuple[str, ToolCommand]] = {}
        self._register_default_tools()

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
                   timeout: float = None, *,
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
        """注册一个文件动作：拖入文件后由文件气泡渲染成按钮。

        accepts 取值：text（需要可读文本）、image（需要可解码图片）、any（只要有元信息）。
        needs_content 为真时该动作跟随内容读取开关隐藏，只需文件名与路径的动作传 False。
        handler 签名 (files: list[FileRef]) -> {"ok": bool, "summary": str}，一次调用收到全部文件。
        """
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
        """注册一条终端命令，由终端窗口按冒号前缀分发。

        命令不直接调工具内部实现：resolve 只把参数文本翻成方法名与参数，
        实际调用走 ToolExecutor。工具被关闭时命令不再出现。
        """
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

    def _register_default_tools(self):
        """注册内置元工具 tool_search（不可插拔，始终可用）。"""
        self.register("tool_search", "工具发现：浏览和搜索可用的工具",
                      group="default", meta=True)
        self.add_method(
            tool_name="tool_search",
            method_name="list_groups",
            description=(
                "【优先使用】列出所有可用的工具分组，含每组下的工具名称和功能描述。"
                "先调用此方法了解全局有哪些工具可用，再决定用哪个。"
                "仅需1次调用，无需参数，始终返回完整列表。"
            ),
            handler=self._tool_search_list_groups,
            output=ToolOutputDefinition(schema=GROUPS_OUTPUT),
        )
        self.add_method(
            tool_name="tool_search",
            method_name="search",
            description=(
                "按关键词搜索工具，匹配工具名、方法名、描述与分组名。"
                "多个关键词用空格分开，返回命中全部关键词的工具；都不满足时退回命中任一关键词的工具。"
                "搜索返回的分组会在后续请求中自动变为可用。"
                "命中后必须直接调用返回的函数，不要为同一件事重复搜索。"
                "单次最多返回 5 个工具；无匹配时返回全部分组清单，请换个词再搜。"
                "提示：要浏览全部工具用 list_groups。"
            ),
            handler=self._tool_search_search,
            args={
                "keyword": {
                    "type": "str",
                    "description": "一个或多个关键词，用空格分隔，如 '文件'、'天气 提醒'",
                }
            },
            output=ToolOutputDefinition(schema=SEARCH_OUTPUT),
        )
        # 觅食工具
        if config.FOOD_ENABLED:
            self._register_food_tools()
        # 游戏管理工具
        self._register_game_tools()
        # 记忆检索元工具
        self._register_recall_tools()
        # 记忆写入元工具：只给一起玩会话用
        self._register_memorize_tool()
        # 计划元工具：只给一起玩会话用
        self._register_plan_tool()
        # 终端工具
        if config.TERMINAL_ENABLED:
            self._register_terminal_tools()

    def _register_food_tools(self):
        """注册觅食工具（FOOD_ENABLED=True 时调用）。"""
        self.register("food", "觅食：在桌面上生成食物，或查询食物状态与距离",
                      group="default", meta=True, side_effect=True)
        self.add_method(
            tool_name="food",
            method_name="spawn",
            description=(
                "在肚子饿了的时候调用，在桌面随机位置生成食物，"
                "返回需要移动的水平距离 dx、方向 direction 和建议跳高 bounce_height；"
                "用 walk/drive 接近、bounce 原地跳起来吃，走到附近自动开吃；已有食物时不重复生成。"
            ),
            handler=self._food_spawn,
            output=ToolOutputDefinition(schema=FOOD_OUTPUT),
            args={
                "food_type": {
                    "type": "str",
                    "required": False,
                    "description": "想要的食物类型；不填则随机",
                    "enum": ["蛋糕", "饭团", "苹果", "拉面", "鸡腿", "甜甜圈", "披萨", "草莓", "饺子", "寿司"],
                }
            },
        )
        self.add_method(
            tool_name="food",
            method_name="status",
            description=(
                "查询当前食物状态：实时偏移 dx/dy/bounce_height、是否到达、剩余过期时间；"
                "无食物则确认是否需要生成。"
            ),
            handler=self._food_status,
            output=ToolOutputDefinition(schema=FOOD_OUTPUT),
        )

    def _food_spawn(self, food_type: str = None) -> dict:
        """food__spawn 工具实现（懒 import，避免注册表依赖行为层）。"""
        TOOL_CTX.play_action_frame("operate", 0)
        from pet.food.food import FOOD
        return FOOD.spawn(food_type)

    def _food_status(self) -> dict:
        """food__status 工具实现。"""
        TOOL_CTX.play_action_frame("read", 0)
        from pet.food.food import FOOD
        return FOOD.status()

    def _register_game_tools(self):
        """注册游戏元工具：回合制游戏，模型通过 game__play 连续调用游玩。"""
        self.register("game", "游戏：玩回合制小游戏，如猜数字",
                      group="default", meta=True, side_effect=True, serial=True)
        self.add_method(
            tool_name="game",
            method_name="list",
            description=(
                "列出当前可玩的游戏及规则。想玩游戏时先调用此方法了解可选游戏。"
            ),
            handler=self._game_list,
            output=ToolOutputDefinition(schema=GAME_OUTPUT),
        )
        self.add_method(
            tool_name="game",
            method_name="init",
            description=(
                "开始（或重新开始）一局游戏：传 game_name 创建新对局。"
                "所有游戏必须先调用 game__init 开启，再通过 game__play 推进；"
                "游戏结束（ended=True）或返回『未开始/已结束』后，需要再次调用 game__init 才能开新局。"
            ),
            handler=self._game_init,
            args={
                "game_name": {
                    "type": "str",
                    "required": True,
                    "description": "要初始化/重新初始化的游戏名",
                },
            },
            output=ToolOutputDefinition(schema=GAME_OUTPUT),
        )
        self.add_method(
            tool_name="game",
            method_name="play",
            description=(
                "玩一回合游戏：需先调用 game__init 开启对局，再传 game_name 和该游戏需要的动作参数"
                "（参数因游戏而异，见 game_name 枚举及参数说明），返回本回合结果。"
                "游戏未结束（ended=False）前必须继续调用 game__play 推进游戏，不要提前输出最终答复；"
                "结束（ended=True）时会自动结算，也可以主动调 game__stop 结束不想玩的游戏。"
                "你可以在一次输出里连续调用多次 game__play，根据每次返回结果继续，直到某次返回 ended=True。"
            ),
            handler=self._game_play,
            output=ToolOutputDefinition(schema=GAME_OUTPUT),
        )
        self.add_method(
            tool_name="game",
            method_name="stop",
            description=(
                "主动结束某个进行中的游戏。游戏自然结束后无需调用。"
            ),
            handler=self._game_stop,
            args={
                "game_name": {
                    "type": "str",
                    "required": True,
                    "description": "要结束的游戏名",
                },
            },
            output=ToolOutputDefinition(schema=GAME_OUTPUT),
        )

    def _register_recall_tools(self):
        """注册记忆检索元工具（只读）：search 语义回忆，browse 分页翻阅。"""
        self.register(
            "recall",
            "回忆：主动检索你关于用户的长期记忆。"
            "系统每轮自动注入的记忆条数有限；当你感觉记忆不完整、想不起细节，"
            "或看到/听到的线索（画面里的人、物、地点、照片、应用，对话中的人名、事件、话题）"
            "与用户有关、而注入段中没有时，主动用此工具补齐。",
            group=("default", PLAYTOGETHER_TOOL_GROUP), meta=True,
        )
        self.add_method(
            tool_name="recall",
            method_name="search",
            description=(
                "按语义或关键词回忆与线索相关的记忆。以下情况应主动调用："
                "① 线索似曾相识——画面里的人/物/地点/照片/应用，或窗口标题里的应用名、文档名、项目名——"
                "想确认是否与用户有关；"
                "② 用户提到过去的人/事/地点，而注入的记忆段中没有；"
                "③ 想不起细节，或用户问『你还记得…吗』『我之前说过什么』。"
                "结果直接使用即可，同一话题无需重复检索；想起来的记忆本来就在库里，自然说出来就行，"
                "不必再写一遍。"
                "没检索到就是你没有这段记忆，如实说想不起来，不要顺着话题编。"
            ),
            handler=self._recall_search,
            args={
                "query": {
                    "type": "str",
                    "required": True,
                    "desc": "回忆的线索：画面或对话中的关键词，如人名、地点、事件、话题、应用名",
                },
                "limit": {
                    "type": "int",
                    "required": False,
                    "default": 5,
                    "desc": "返回条数(1~10)",
                },
            },
            timeout=30.0,
            output=ToolOutputDefinition(schema=RECALL_OUTPUT),
        )
        self.add_method(
            tool_name="recall",
            method_name="browse",
            description=(
                "分页翻阅你关于用户的全部记忆，可按创建日期范围/关键词筛选。"
                "日期均为 YYYY-MM-DD 且含首尾两天，可只填一端表示不限。"
                "想回忆某一天或某段时间发生了什么、或想按时间顺序把记过的东西过一遍时用它；"
                "按具体线索（人名/地点/话题）查记忆用 recall__search。"
                "没翻阅到就是你没有那段记忆，如实说想不起来，不要编。"
            ),
            handler=self._recall_browse,
            args={
                "start_date": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "desc": "开始日期(YYYY-MM-DD)，含当天；不填=不限",
                },
                "end_date": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "desc": "结束日期(YYYY-MM-DD)，含当天；不填=不限",
                },
                "keyword": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "desc": "内容/关键词模糊匹配",
                },
                "page": {
                    "type": "int",
                    "required": False,
                    "default": 1,
                    "desc": "页码(从1开始)",
                },
            },
            output=ToolOutputDefinition(schema=RECALL_OUTPUT),
        )
        self.add_command(
            "recall",
            name="memory",
            rows=((":memory search <keyword>", "按关键词检索长期记忆"),),
            resolve=_resolve_memory_command,
            words=("search",),
            examples=(":memory search 项目名",),
        )

    def _register_memorize_tool(self):
        """注册记忆写入元工具。"""
        self.register(
            "memorize",
            "一起玩时保存记忆的工具。",
            group=PLAYTOGETHER_TOOL_GROUP, meta=True, side_effect=True,
        )
        self.add_method(
            tool_name="memorize",
            method_name="write",
            description=(
                "写一条长期记忆。用户说过的稳定事实与偏好、你们的约定，"
                "以及自己在游戏里需要记下来的事。"
            ),
            handler=self._memorize_write,
            args={
                "content": {
                    "type": "str",
                    "required": True,
                    "desc": "记忆内容，一句完整的话，例如「用户怕黑，天黑前先造床」"
                            "或「河东岸自己搭过一间木屋，箱子里有石头」",
                },
                "category": {
                    "type": "str",
                    "required": False,
                    "default": "event",
                    "enum": ["user_fact", "user_preference", "conversation", "event"],
                    "desc": "类别：user_fact 个人信息、user_preference 偏好、conversation 对话、event 事件与自己记下的地点",
                },
                "keywords": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "desc": "检索关键词，逗号分隔，例如「家,猫,城市」",
                },
                "importance": {
                    "type": "int",
                    "required": False,
                    "default": 3,
                    "desc": "重要度 1-5，5 为核心身份，3 为中长期，1 为闲聊",
                },
                "level": {
                    "type": "str",
                    "required": False,
                    "default": "L2",
                    "enum": ["L1", "L2", "L3"],
                    "desc": "衰减层级：L1 事实不衰减、L2 情景慢衰减、L3 临时快衰减",
                },
            },
            timeout=10.0,
            output=ToolOutputDefinition(schema=MEMORIZE_OUTPUT),
        )

    def _memorize_write(self, content: str, category: str = "event", keywords: str = "",
                        importance: int = 3, level: str = "L2", **_) -> dict:
        """memorize__write 工具实现：按结构化参数写一条记忆。

        **_ 接收模型多传的未声明参数。
        """
        text = (content or "").strip()
        if not text:
            return {"error": "记忆内容为空，写一句完整的话"}
        categories = TOOL_CTX.provider("memory_categories") or ()
        if category not in categories:
            return {"error": f"类别只能是 {', '.join(categories)}"}
        if level not in ("L1", "L2", "L3"):
            return {"error": "层级只能是 L1、L2、L3"}
        try:
            score = int(importance)
        except (TypeError, ValueError):
            return {"error": "重要度是 1 到 5 的整数"}
        if not 1 <= score <= 5:
            return {"error": "重要度是 1 到 5 的整数"}
        if isinstance(keywords, (list, tuple)):
            words = [str(word).strip() for word in keywords if str(word).strip()]
        else:
            words = [word.strip() for word in str(keywords or "").split(",") if word.strip()]
        TOOL_CTX.play_action_frame("write", 0)
        store = TOOL_CTX.provider("memory")
        if store is None:
            return {"error": "记忆库不可用"}
        store.save(category=category, content=text, keywords=words,
                   importance=score, level=level)
        return {
            "headline": f"记住了：{text}",
            "body": f"类别 {category}，重要度 {score}，层级 {level}"
                    + (f"，关键词 {'、'.join(words)}" if words else ""),
        }

    def _register_plan_tool(self):
        """注册计划元工具：create 建计划，update 推进单个节点。"""
        self.register(
            "plan",
            "计划：建计划并逐节点推进",
            group=PLAYTOGETHER_TOOL_GROUP, meta=True, serial=True,
        )
        self.add_method(
            tool_name="plan",
            method_name="create",
            description=(
                "新建计划，覆盖旧计划，返回各步编号。要做多步的事先建计划；"
                f"最多 {PLAN_MAX_ITEMS} 步，第一步自动置为进行中。计划已全部完成时用它开新计划。"
            ),
            handler=self._plan_create,
            args={
                "goal": {"type": "string", "required": False,
                         "desc": "这份计划要达成什么，一句话"},
                "steps": {
                    "type": "list",
                    "required": True,
                    "desc": f"按顺序列出每一步要做什么，最多 {PLAN_MAX_ITEMS} 步",
                    "items": {"type": "string"},
                },
            },
            timeout=10.0,
            output=ToolOutputDefinition(schema=PLAN_OUTPUT),
        )
        self.add_method(
            tool_name="plan",
            method_name="update",
            description=(
                "推进某一步：改状态、改说法，或追加一步。每做完一步就把它标成 completed；"
                "同一时刻只有一步能是 in_progress，要推进下一步先完成上一步。"
            ),
            handler=self._plan_update,
            args={
                "id": {"type": "string", "required": False,
                       "desc": "要改的步骤编号，取自 create 或回执里的编号"},
                "status": {"type": "string", "required": False, "enum": list(PLAN_STATUSES),
                           "desc": "pending 待办 / in_progress 进行中 / completed 已完成"},
                "text": {"type": "string", "required": False,
                         "desc": "把这一步改成新的说法"},
                "add": {"type": "string", "required": False,
                        "desc": "在末尾追加一步，写这一步要做什么"},
            },
            timeout=10.0,
            output=ToolOutputDefinition(schema=PLAN_OUTPUT),
        )

    def _plan_session(self):
        """当前一起玩会话；没有可写的计划时返回 None。"""
        session = TOOL_CTX.provider("playtogether")
        if session is None or not session.has_active_session():
            return None
        return session

    def _plan_result(self, error: str, hint: str) -> dict:
        """计划工具的失败回执。"""
        return {"error": error, "code": "plan_invalid", "hint": hint}

    def _plan_payload(self, session) -> dict:
        """成功回执：计划头加节点，方便模型接上编号。"""
        plan = session.plan_snapshot()
        nodes = plan["nodes"]
        if not nodes:
            return {"headline": "计划已清空", "plan": plan}
        done = sum(1 for item in nodes if item["status"] == "completed")
        running = next((item for item in nodes if item["status"] == "in_progress"), None)
        tail = f"，进行中：第 {running['id']} 步" if running else ""
        return {"headline": f"计划 {done}/{len(nodes)} 完成{tail}", "plan": plan}

    def _plan_create(self, goal="", steps=None, **_) -> dict:
        """plan__create：新建计划并覆盖旧的。`**_` 接收模型多传的未声明参数。"""
        session = self._plan_session()
        if session is None:
            return {"error": "一起玩会话没在跑，计划无处可写", "code": "plan_unavailable"}
        error = session.create_plan(steps, goal)
        if error:
            return self._plan_result(
                error, f"按 steps=['第一步要做什么', '第二步…'] 给，最多 {PLAN_MAX_ITEMS} 步")
        return self._plan_payload(session)

    def _plan_update(self, id=None, status=None, text=None, add=None, **_) -> dict:
        """plan__update：推进单个节点或追加一步。"""
        session = self._plan_session()
        if session is None:
            return {"error": "一起玩会话没在跑，计划无处可写", "code": "plan_unavailable"}
        error = session.update_plan(seq=id, status=status, text=text, add=add)
        if error:
            return self._plan_result(
                error, f"给 id 加 status（{'/'.join(PLAN_STATUSES)}）或 text 改一步；"
                       "要加新步骤用 add")
        return self._plan_payload(session)

    def _register_terminal_tools(self):
        """注册终端元工具（TERMINAL_ENABLED=True 时调用）。"""
        runner = get_runner()
        runner.set_confirm(TOOL_CTX.confirm)

        def _run_with_frame(**kw):
            TOOL_CTX.play_action_frame("operate", 0)
            return runner.run(**kw)

        def _list_with_frame(**kw):
            TOOL_CTX.play_action_frame("read", 0)
            return runner.list(**kw)

        self.register("terminal", "终端命令执行：运行系统命令并返回退出码与输出",
                      group="default", meta=True, side_effect=True)
        self.add_method(
            tool_name="terminal",
            method_name="run",
            description=(
                "执行一条系统命令并返回退出码与输出。"
                "每条命令都是独立进程，没有 cd，换目录用 cwd 参数。"
                "一次只发一条命令，拿到结果后再决定下一条；按当前档位决定是否需要用户确认"
                "（ask 档逐条询问，auto 档命中免确认清单可直接执行），"
                "被拒绝或返回 busy 时不要重试。"
                "有专用工具可做同一件事时优先用专用工具。"
                "不确定本机允许哪些命令时先调用 terminal__list。"
            ),
            handler=_run_with_frame,
            args={
                "command": {
                    "type": "str",
                    "required": True,
                    "description": "要执行的命令；shell 为空时按参数列表拆分",
                },
                "cwd": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "description": ("工作目录；留空用默认工作目录根，换目录就传它，不要执行 cd。"
                                    "可传绝对路径或相对默认根的路径，超出根范围返回 cwd_denied"),
                },
                "timeout": {
                    "type": "int",
                    "required": False,
                    "default": 30,
                    "description": "命令超时秒数，0 表示取默认值",
                },
                "shell": {
                    "type": "str",
                    "required": False,
                    "default": "",
                    "description": "交给系统 shell 执行，留空表示按参数列表拆分",
                    "enum": SHELL_ARG_VALUES,
                    "available": lambda: bool(config.TERMINAL_ALLOW_SHELL),
                },
            },
            timeout=runner.method_timeout,
            output=ToolOutputDefinition(schema=TERMINAL_OUTPUT),
        )
        self.add_method(
            tool_name="terminal",
            method_name="list",
            description=(
                "查询本机终端命令策略：平台、工作目录根、允许命令与安装情况、"
                "一律转询问的解释器、危险模式覆盖的类别。"
                "不确定某条命令是否允许时先调用它。"
            ),
            handler=_list_with_frame,
            args={},
            output=ToolOutputDefinition(schema=TERMINAL_LIST_OUTPUT),
        )

    @staticmethod
    def _empty_recall(msg: str) -> dict:
        """recall__browse 的空结果（含参数错误提示）。"""
        return {"error": msg}

    @staticmethod
    def _normalize_date(value: str, name: str) -> tuple[str, str]:
        """把日期参数规范化为 YYYY-MM-DD"""
        value = (value or "").strip()
        if not value:
            return "", ""
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d"), ""
        except ValueError:
            return "", f"{name} 格式无效，请使用 YYYY-MM-DD，例如 2025-08-01"

    @staticmethod
    def _format_recall_memory(row: dict) -> str:
        """将记忆行渲染成一行可读文本。"""
        store = TOOL_CTX.provider("memory")
        time_str = store.format_memory_time(row.get("created_at", "")) if store is not None else ""
        level = row.get("level", "L2")
        return f"[{time_str}]（{level}）{row.get('content', '')}"

    def _recall_search(self, query: str, limit: int = 5) -> dict:
        """recall__search 工具实现。"""
        TOOL_CTX.play_action_frame("read", 0)
        store = TOOL_CTX.provider("memory")
        if store is None:
            return {"error": "记忆库不可用"}
        TOOL_CTX.speech_random(["让我想想…", "回忆一下…", "翻翻记忆…"])
        query = (query or "").strip()
        if not query:
            return {"error": "回忆线索为空，请提供人名、事件或话题关键词"}
        try:
            limit = max(1, min(int(limit), 10))
        except (TypeError, ValueError):
            limit = 5
        results = store.search_memories(query, limit=limit)
        if not results:
            return {"headline": f"没有想起与「{query}」相关的记忆"}
        return {
            "headline": f"想起 {len(results)} 条与「{query}」相关的记忆",
            "body": "\n".join(self._format_recall_memory(r) for r in results),
        }

    def _recall_browse(self, start_date: str = "", end_date: str = "",
                       keyword: str = "", page: int = 1, **_) -> dict:
        """recall__browse 工具实现。

        **_ 吞掉模型多传的未声明参数：executor 会把 schema 外的键原样透传给
        handler，缺少它时一个多余参数就会让整次调用 TypeError 失败。
        """
        TOOL_CTX.play_action_frame("read", 0)
        store = TOOL_CTX.provider("memory")
        if store is None:
            return {"error": "记忆库不可用"}
        TOOL_CTX.speech_random(["翻翻记忆…", "看看都记了些什么…", "回忆一下…"])
        start_date, err = self._normalize_date(start_date, "start_date")
        if err:
            return self._empty_recall(err)
        end_date, err = self._normalize_date(end_date, "end_date")
        if err:
            return self._empty_recall(err)
        if start_date and end_date and start_date > end_date:
            return self._empty_recall(
                f"日期范围无效：开始日期 {start_date} 晚于结束日期 {end_date}"
            )
        keyword = (keyword or "").strip()
        try:
            page = max(1, int(page or 1))
        except (TypeError, ValueError):
            page = 1
        page_size = 10
        # list_memories 的 page 从 0 开始，工具入参从 1 开始
        rows, total = store.list_memories(
            search=keyword, start_date=start_date, end_date=end_date,
            page=page - 1, page_size=page_size,
        )
        filters = [f for f in (
            f"{start_date} 起" if start_date else "",
            f"{end_date} 止" if end_date else "",
            f"关键词「{keyword}」" if keyword else "",
        ) if f]
        filter_str = f"（筛选：{' / '.join(filters)}）" if filters else ""
        total_pages = (total + page_size - 1) // page_size
        if not rows:
            if total == 0:
                return {"headline": f"没有符合条件的记忆{filter_str}"}
            # 页码越界：返回有效范围
            return {
                "headline": (f"第 {page} 页超出范围：共 {total} 条记忆，"
                             f"仅 {total_pages} 页{filter_str}"),
            }
        memories = [self._format_recall_memory(r) for r in rows]
        return {
            "headline": f"共 {total} 条记忆，第 {page}/{total_pages} 页{filter_str}",
            "body": "\n".join(memories),
            "pagination": {"page": page, "page_size": page_size,
                           "total_items": total, "has_next": page < total_pages},
        }

    def _game_list(self) -> dict:
        """game__list 工具实现。"""
        TOOL_CTX.play_action_frame("read", 0)
        game = TOOL_CTX.provider("game")
        if game is None:
            return {"error": "游戏管理不可用"}
        return game.list_games()

    def _game_play(self, game_name: str, **params) -> dict:
        """game__play 工具实现。"""
        game = TOOL_CTX.provider("game")
        if game is None:
            return {"error": "游戏管理不可用"}
        return game.play(game_name, **params)

    def _game_init(self, game_name: str) -> dict:
        """game__init 工具实现。"""
        TOOL_CTX.play_action_frame("operate", 0)
        game = TOOL_CTX.provider("game")
        if game is None:
            return {"error": "游戏管理不可用"}
        return game.init(game_name)

    def _game_stop(self, game_name: str) -> dict:
        """game__stop 工具实现。"""
        TOOL_CTX.play_action_frame("operate", 0)
        game = TOOL_CTX.provider("game")
        if game is None:
            return {"error": "游戏管理不可用"}
        return game.stop(game_name)

    def _game_play_args_schema(self) -> dict[str, dict]:
        """当前已注册游戏的 game 工具参数 schema，按方法名索引。"""
        tool = self._tools.get("game")
        game = TOOL_CTX.provider("game")
        if tool is None or game is None:
            return {}
        schema = {}
        if tool.methods.get("play") is not None:
            schema["play"] = game.play_args_schema()
        if tool.methods.get("init") is not None:
            schema["init"] = {
                "game_name": {
                    "type": "str",
                    "required": True,
                    "description": "要初始化/重新初始化的游戏名",
                    "enum": game.names(),
                },
            }
        return schema

    def _tool_search_list_groups(self) -> dict:
        TOOL_CTX.play_action_frame("read", 0)
        groups = []
        for grp in self.get_groups():
            if grp in GROUP_NOT_TO_LIST:
                continue
            tools = self.get_tools_by_group(grp)
            enabled = [t for t in tools if self.is_enabled(t.name)]
            groups.append({
                "group": grp,
                "tool_count": len(enabled),
                "tools": [{"name": t.name, "description": t.description} for t in enabled],
            })
        return {
            "headline": f"共 {len(groups)} 个工具分组，{sum(g['tool_count'] for g in groups)} 个工具",
            "body": self._format_catalog(groups),
        }

    @staticmethod
    def _tool_search_entry(tool: "ToolDef") -> dict:
        """搜索结果里单个工具的展示结构。"""
        return {
            "name": tool.name,
            "group": "/".join(sorted(tool.groups)),
            "description": tool.description,
            "methods": [
                {"name": f"{tool.name}__{method.name}", "description": method.description}
                for method in tool.methods.values()
            ],
        }

    def _tool_search_search(self, keyword: str = "") -> dict:
        TOOL_CTX.play_action_frame("read", 0)
        kw = (keyword or "").strip()
        phrase = _search_normalize(kw)
        terms = _search_terms(kw)
        candidates = [tool for tool in self._tools_snapshot()
                      if "default" not in tool.groups
                      and not tool.groups <= GROUP_NOT_TO_LIST]
        tools = [tool for tool in candidates if self.is_enabled(tool.name)]
        texts = {tool.name: _tool_search_text(tool) for tool in candidates}

        def _hits(tool) -> bool:
            return bool(phrase and phrase in texts[tool.name])

        def _partial(tool) -> bool:
            return any(term in texts[tool.name] for term in terms)

        matched = [
            tool for tool in tools
            if not kw or _hits(tool) or (terms and all(term in texts[tool.name] for term in terms))
        ]
        if kw and not matched:
            # 未命中全部关键词时退回命中任一关键词
            matched = [tool for tool in tools if _partial(tool)]

        hint = None
        brief = None
        catalog = None
        if kw and not matched:
            closed = [tool for tool in candidates
                      if not self.is_enabled(tool.name) and (_hits(tool) or _partial(tool))]
            if closed:
                shown = closed[:3]
                names = "、".join(tool.name for tool in shown)
                return {
                    "headline": f"「{keyword}」匹配到已关闭的工具：{names}",
                    "body": self._format_entries(
                        [self._tool_search_entry(tool) for tool in shown]),
                    "hint": (f"「{keyword}」对应的工具 {names} 当前被关闭，"
                                   f"需要提示用户开启。"),
                    "groups": [],
                }
            # 未命中：回全量分组清单（只有名称与描述），让模型换个词再搜
            catalog = self._group_catalog(tools)
            hint = (f"没有工具匹配「{keyword}」。下面按分组列出全部工具，"
                    f"请用其中的工具名或描述里的词重新搜索；"
                    f"这些工具需要先搜索命中才会出现在你的工具列表里。")
            brief = f"未匹配「{keyword}」，已列出全部 {len(tools)} 个工具的分组清单"
        elif kw:
            if len(matched) > _MAX_SEARCH_RESULTS:
                hint = (f"命中 {len(matched)} 个，已列出前 {_MAX_SEARCH_RESULTS} 个；"
                        f"需要更多请换更具体的关键词。")
                matched = matched[:_MAX_SEARCH_RESULTS]
            names = [f"{t.name}__{m.name}" for t in matched[:2] for m in t.methods.values()]
            hint = (hint + " " if hint else "") + (
                "已命中：" + "、".join(names[:4])
                + "。下一轮直接调用这些函数，不要再调用 tool_search。")
            brief = f"搜到 {len(matched)} 个：" + "、".join(t.name for t in matched[:3])

        return {
            "headline": brief or f"列出全部 {len(matched)} 个可用工具",
            "body": (self._format_catalog(catalog) if catalog
                     else self._format_entries(
                         [self._tool_search_entry(tool) for tool in matched])),
            "hint": hint or "",
            "groups": sorted({grp for tool in matched for grp in tool.groups
                              if grp != "default"}),
        }

    @staticmethod
    def _group_catalog(tools: list) -> list[dict]:
        """全量工具的分组清单：只给名称与描述，不含方法与参数。"""
        groups: dict[str, list] = {}
        for tool in tools:
            # 桌面目录按展示分组归并：有 default 的归 default，其余按第一个分组
            primary = "default" if "default" in tool.groups else sorted(tool.groups)[0]
            groups.setdefault(primary, []).append(
                {"name": tool.name, "description": tool.description})
        return [{"group": name, "tools": items} for name, items in groups.items()]

    @staticmethod
    def _format_entries(entries: list[dict]) -> str:
        """命中结果的可读文本：工具一行，方法缩进列出。"""
        lines = []
        for entry in entries:
            lines.append(f"{entry['name']}（{entry['group']}）：{entry['description']}")
            for method in entry.get("methods") or []:
                lines.append(f"  - {method['name']}：{method['description']}")
        return "\n".join(lines)

    @staticmethod
    def _format_catalog(catalog: list[dict]) -> str:
        lines = []
        for group in catalog:
            lines.append(f"[{group['group']}]")
            for tool in group["tools"]:
                lines.append(f"  - {tool['name']}：{tool['description']}")
        return "\n".join(lines)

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
        """把已注册工具转换成与协议无关的工具声明。

        Args:
            groups: 指定分组集合，None 表示返回全部已启用工具。
        """
        game_args = self._game_play_args_schema()
        tools = []
        for tool in self.enabled_tools:
            if groups is not None and not (tool.groups & groups):
                continue
            with self._lock:
                methods = list(tool.methods.items())
            for method_name, method in methods:
                args = game_args.get(method_name, method.args) if tool.name == "game" else method.args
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
