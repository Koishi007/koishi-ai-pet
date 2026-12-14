"""tool_search 元工具：工具分组浏览与关键词搜索。"""

import re

from pet.tools.context import TOOL_CTX
from pet.tools.output import HEADLINE_SCHEMA, ToolOutputDefinition


_SEARCH_SPLIT = re.compile(r"[\s,，、;；/|+&]+")

# 单次搜索最多返回的工具数
_MAX_SEARCH_RESULTS = 5

def _search_normalize(text: str) -> str:
    """搜索归一化：小写并去掉全部空白。"""
    return "".join((text or "").lower().split())



def _search_terms(keyword: str) -> list[str]:
    """按空白与常见分隔符把关键词拆成词，归一化后丢弃空串。"""
    return [t for t in (_search_normalize(part) for part in _SEARCH_SPLIT.split(keyword or "")) if t]


def _tool_search_text(tool) -> str:
    """工具的可搜索文本：名称、分组、描述，以及每个方法的短名与全名。"""
    parts = [tool.name, *sorted(tool.groups), tool.description]
    for method in tool.methods.values():
        parts.append(method.name)
        # 全名也进索引
        parts.append(f"{tool.name}__{method.name}")
        parts.append(method.description)
    return _search_normalize(" ".join(parts))


SEARCH_OUTPUT = {
"type": "object",
"required": ["headline"],
"properties": {
    "headline": HEADLINE_SCHEMA,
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
    "headline": HEADLINE_SCHEMA,
    "body": {"type": "string", "x-role": "body", "description": "按分组列出的工具清单"},
},
}


def register(registry):
    """注册内置元工具 tool_search（不可插拔，始终可用）。"""
    registry.register("tool_search", "工具发现：浏览和搜索可用的工具",
                  group="default", meta=True)
    registry.add_method(
        tool_name="tool_search",
        method_name="list_groups",
        description=(
            "【优先使用】列出所有可用的工具分组，含每组下的工具名称和功能描述。"
            "先调用此方法了解全局有哪些工具可用，再决定用哪个。"
            "仅需1次调用，无需参数，始终返回完整列表。"
        ),
        handler=lambda: _list_groups(registry),
        output=ToolOutputDefinition(schema=GROUPS_OUTPUT),
    )
    registry.add_method(
        tool_name="tool_search",
        method_name="search",
        description=(
            "按关键词搜索工具，匹配工具名、方法名、描述与分组名。"
            "多个关键词用空格分开，返回命中全部关键词的工具；都不满足时退回命中任一关键词的工具。"
            "搜索返回的分组会在后续请求中自动变为可用。"
            "命中后必须直接调用返回的函数，不要为同一件事重复搜索。"
            "单次最多返回 5 个工具；无匹配时返回全部分组清单，请换个词再搜。"
        ),
        handler=lambda keyword="": _search(registry, keyword),
        args={
            "keyword": {
                "type": "str",
                "description": "一个或多个关键词，用空格分隔，如 '文件'、'天气 提醒'",
            }
        },
        output=ToolOutputDefinition(schema=SEARCH_OUTPUT),
    )


def _list_groups(registry) -> dict:
    TOOL_CTX.play_action_frame("read", 0)
    groups = []
    for grp in registry.get_groups():
        tools = registry.get_tools_by_group(grp)
        enabled = [t for t in tools if registry.is_enabled(t.name)]
        groups.append({
            "group": grp,
            "tool_count": len(enabled),
            "tools": [{"name": t.name, "description": t.description} for t in enabled],
        })
    return {
        "headline": f"共 {len(groups)} 个工具分组，{sum(g['tool_count'] for g in groups)} 个工具",
        "body": _format_catalog(groups),
    }

def _entry(tool) -> dict:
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

def _search(registry, keyword: str = "") -> dict:
    TOOL_CTX.play_action_frame("read", 0)
    kw = (keyword or "").strip()
    phrase = _search_normalize(kw)
    terms = _search_terms(kw)
    candidates = [tool for tool in [registry.get_tool(n) for n in registry.tool_names]
                  if "default" not in tool.groups]
    tools = [tool for tool in candidates if registry.is_enabled(tool.name)]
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
                  if not registry.is_enabled(tool.name) and (_hits(tool) or _partial(tool))]
        if closed:
            shown = closed[:3]
            names = "、".join(tool.name for tool in shown)
            return {
                "headline": f"「{keyword}」匹配到已关闭的工具：{names}",
                "body": _format_entries(
                    [_entry(tool) for tool in shown]),
                "hint": (f"「{keyword}」对应的工具 {names} 当前被关闭，"
                               f"需要提示用户开启。"),
                "groups": [],
            }
        # 未命中：回全量分组清单（只有名称与描述），让模型换个词再搜
        catalog = _group_catalog(tools)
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
        "body": (_format_catalog(catalog) if catalog
                 else _format_entries(
                     [_entry(tool) for tool in matched])),
        "hint": hint or "",
        "groups": sorted({grp for tool in matched for grp in tool.groups
                          if grp != "default"}),
    }

def _group_catalog(tools: list) -> list[dict]:
    """全量工具的分组清单：只给名称与描述，不含方法与参数。"""
    groups: dict[str, list] = {}
    for tool in tools:
        # 桌面目录按展示分组归并：有 default 的归 default，其余按第一个分组
        primary = "default" if "default" in tool.groups else sorted(tool.groups)[0]
        groups.setdefault(primary, []).append(
            {"name": tool.name, "description": tool.description})
    return [{"group": name, "tools": items} for name, items in groups.items()]

def _format_entries(entries: list[dict]) -> str:
    """命中结果的可读文本：工具一行，方法缩进列出。"""
    lines = []
    for entry in entries:
        lines.append(f"{entry['name']}（{entry['group']}）：{entry['description']}")
        for method in entry.get("methods") or []:
            lines.append(f"  - {method['name']}：{method['description']}")
    return "\n".join(lines)

def _format_catalog(catalog: list[dict]) -> str:
    lines = []
    for group in catalog:
        lines.append(f"[{group['group']}]")
        for tool in group["tools"]:
            lines.append(f"  - {tool['name']}：{tool['description']}")
    return "\n".join(lines)
