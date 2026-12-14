"""recall 元工具：长期记忆检索。"""

from datetime import datetime

from pet.tools.context import TOOL_CTX
from pet.tools.output import HEADLINE_SCHEMA, PAGINATION_SCHEMA, ToolOutputDefinition


RECALL_OUTPUT = {
"type": "object",
"required": ["headline"],
"properties": {
    "headline": HEADLINE_SCHEMA,
    "body": {"type": "string", "x-role": "body", "description": "每条记忆一行"},
    "pagination": {**PAGINATION_SCHEMA},
},
}


def _resolve_memory_command(arg: str) -> tuple[str, dict]:
    """把 `:memory search <keyword>` 翻成 recall__search 的参数。"""
    parts = str(arg or "").split(None, 1)
    if len(parts) < 2 or parts[0].lower() != "search":
        raise ValueError("缺少参数：检索关键词")
    return "search", {"query": parts[1].strip(), "limit": 5}


def register(registry):
    """注册记忆检索元工具（只读）：search 语义回忆，browse 分页翻阅。"""
    registry.register(
        "recall",
        "回忆：主动检索你关于用户的长期记忆。"
        "系统每轮自动注入的记忆条数有限；当你感觉记忆不完整、想不起细节，"
        "或看到/听到的线索（画面里的人、物、地点、照片、应用，对话中的人名、事件、话题）"
        "与用户有关、而注入段中没有时，主动用此工具补齐。",
        group="default", meta=True,
    )
    registry.add_method(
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
        handler=_search,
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
    registry.add_method(
        tool_name="recall",
        method_name="browse",
        description=(
            "分页翻阅你关于用户的全部记忆，可按创建日期范围/关键词筛选。"
            "日期均为 YYYY-MM-DD 且含首尾两天，可只填一端表示不限。"
            "想回忆某一天或某段时间发生了什么、或想按时间顺序把记过的东西过一遍时用它；"
            "按具体线索（人名/地点/话题）查记忆用 recall__search。"
            "没翻阅到就是你没有那段记忆，如实说想不起来，不要编。"
        ),
        handler=_browse,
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
    registry.add_command(
        "recall",
        name="memory",
        rows=((":memory search <keyword>", "按关键词检索长期记忆"),),
        resolve=_resolve_memory_command,
        words=("search",),
        examples=(":memory search 项目名",),
    )

def _empty_recall(msg: str) -> dict:
    """recall__browse 的空结果（含参数错误提示）。"""
    return {"error": msg}

def _normalize_date(value: str, name: str) -> tuple[str, str]:
    """把日期参数规范化为 YYYY-MM-DD"""
    value = (value or "").strip()
    if not value:
        return "", ""
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d"), ""
    except ValueError:
        return "", f"{name} 格式无效，请使用 YYYY-MM-DD，例如 2025-08-01"

def _format_memory(row: dict) -> str:
    """将记忆行渲染成一行可读文本。"""
    store = TOOL_CTX.provider("memory")
    time_str = store.format_memory_time(row.get("created_at", "")) if store is not None else ""
    level = row.get("level", "L2")
    return f"[{time_str}]（{level}）{row.get('content', '')}"

def _search(query: str, limit: int = 5) -> dict:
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
        "body": "\n".join(_format_memory(r) for r in results),
    }

def _browse(start_date: str = "", end_date: str = "",
                   keyword: str = "", page: int = 1, **_) -> dict:
    """recall__browse 工具实现；**_ 吞掉模型多传的未声明参数。"""
    TOOL_CTX.play_action_frame("read", 0)
    store = TOOL_CTX.provider("memory")
    if store is None:
        return {"error": "记忆库不可用"}
    TOOL_CTX.speech_random(["翻翻记忆…", "看看都记了些什么…", "回忆一下…"])
    start_date, err = _normalize_date(start_date, "start_date")
    if err:
        return _empty_recall(err)
    end_date, err = _normalize_date(end_date, "end_date")
    if err:
        return _empty_recall(err)
    if start_date and end_date and start_date > end_date:
        return _empty_recall(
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
    memories = [_format_memory(r) for r in rows]
    return {
        "headline": f"共 {total} 条记忆，第 {page}/{total_pages} 页{filter_str}",
        "body": "\n".join(memories),
        "pagination": {"page": page, "page_size": page_size,
                       "total_items": total, "has_next": page < total_pages},
    }
